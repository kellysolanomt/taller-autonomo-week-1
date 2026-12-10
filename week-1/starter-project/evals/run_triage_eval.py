"""Evalúa el triaje en MLflow 3: motor por reglas (línea base) vs. agente LangGraph (spec 006).

Valida `evals/datasets/triage_golden.json`, prepara el entorno aislado `db-eval`
(`prepare_eval_environment()`, nunca la base `db`) y ejecuta en el experimento
`incidentops-triage-evals` dos corridas nombradas sobre los mismos 10 casos:
`triage_rules_baseline` y `triage_langgraph_agent`. No modifica ningún archivo de `src/`.

Ejecutar: `uv run --env-file .env python -m evals.run_triage_eval [--skip-judge] [--audit [RUTA]]`.
"""

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

import mlflow
import psycopg
from mlflow.exceptions import MlflowException

from evals.scorers import (
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from evals.scorers.triage_scorers import (
    EXPECTED_AGENT_STRATEGY,
    STRATEGY_BASELINE,
    STRATEGY_FALLBACK,
    VALID_SEVERITIES,
    VALID_TEAMS,
    resolve_judge_model,
)
from evals.seed_corpus import (
    CANONICAL_INCIDENT_IDS,
    SeedRecord,
    UnsafeEvalDatabaseError,
    load_seed_corpus,
    prepare_eval_environment,
    resolve_eval_database_url,
)
from src.adapters.outbound.langgraph_triage_agent import (
    _DEFAULT_LLM_MODEL,
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)
from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore
from src.application.ports import TriageClassifierPort

EXPERIMENT_NAME = "incidentops-triage-evals"
RUN_BASELINE = "triage_rules_baseline"
RUN_AGENT = "triage_langgraph_agent"
DATASETS_DIR = Path(__file__).resolve().parent / "datasets"
DATASET_PATH = DATASETS_DIR / "triage_golden.json"
AUDIT_PATH = DATASETS_DIR / "triage_human_audit.json"
DEFAULT_TRACKING_URI = "http://localhost:5000"

EXPECTED_CASES = 10
AUDIT_LABELS = EXPECTED_CASES * 2  # 10 casos × 2 corridas
AGREEMENT_THRESHOLD = 16  # 80 % de 20 (spec FR-009, SC-005)
FALLBACK_COUNT_METRIC = "heuristic_fallback_count"
UNKNOWN_SIMILAR_TEXT = "(no disponible en el corpus canónico)"

CASE_CATEGORIES = frozenset(
    {
        "regresion_semana_1",
        "trampa_lexica",
        "seguridad_sin_literales",
        "parafraseo_sin_502",
        "similitud_historica",
        "borde_nuevo",
    }
)
_CASE_KEYS = ("case_id", "category", "source", "source_incident_id", "inputs", "expectations")
_INPUT_KEYS = ("incident_id", "raw_text")
_EXPECTATION_KEYS = ("severity", "recommended_team", "expected_agent_strategy", "notes")
_REQUIRED_ENV = ("GEMINI_API_KEY", "EVAL_DATABASE_URL")


# --- Golden Dataset ------------------------------------------------------------------------


def _case_problems(record: Any) -> list[str]:
    """Problemas de un caso aislado (data-model.md §1), como `campo: detalle`."""
    if not isinstance(record, dict):
        return ["el caso no es un objeto JSON"]
    problems = [f"{key}: falta" for key in _CASE_KEYS if key not in record]
    inputs = record.get("inputs") if isinstance(record.get("inputs"), dict) else {}
    expectations = (
        record.get("expectations") if isinstance(record.get("expectations"), dict) else {}
    )
    problems += [f"inputs.{key}: falta" for key in _INPUT_KEYS if key not in inputs]
    problems += [f"expectations.{key}: falta" for key in _EXPECTATION_KEYS if key not in expectations]
    # `predict_fn(**inputs)` solo acepta `incident_id` y `raw_text`: una llave extra lanzaría TypeError.
    problems += [f"inputs.{key}: llave no permitida" for key in sorted(set(inputs) - set(_INPUT_KEYS))]

    if "category" in record and record["category"] not in CASE_CATEGORIES:
        problems.append(f"category: {record['category']!r} no es una categoría válida")
    if "raw_text" in inputs and not str(inputs["raw_text"]).strip():
        problems.append("inputs.raw_text: vacío")
    if "severity" in expectations and expectations["severity"] not in VALID_SEVERITIES:
        problems.append(f"expectations.severity: {expectations['severity']!r} fuera de catálogo")
    if (
        "recommended_team" in expectations
        and expectations["recommended_team"] not in VALID_TEAMS
    ):
        problems.append(
            f"expectations.recommended_team: {expectations['recommended_team']!r} fuera de catálogo"
        )
    if (
        "expected_agent_strategy" in expectations
        and expectations["expected_agent_strategy"] != EXPECTED_AGENT_STRATEGY
    ):
        problems.append(
            "expectations.expected_agent_strategy: debe ser "
            f"{EXPECTED_AGENT_STRATEGY!r}, no {expectations['expected_agent_strategy']!r}"
        )

    # Clarificación 2: un caso basado en un incidente del corpus se evalúa con ese mismo id para
    # que el agente nunca recupere del historial la respuesta del propio caso.
    source_id = record.get("source_incident_id")
    if source_id in CANONICAL_INCIDENT_IDS and inputs.get("incident_id") != source_id:
        problems.append(
            f"inputs.incident_id: debe ser {source_id!r} (su incidente de origen está en el corpus; "
            "con otro id el agente podría recuperar la respuesta del propio caso)"
        )
    return problems


def load_triage_dataset(path: Path = DATASET_PATH) -> list[dict]:
    """Carga y valida el Golden Dataset; devuelve `[{"inputs": ..., "expectations": ...}]`.

    Lanza `ValueError` que nombra el caso y el campo inválidos (spec FR-003, Escenario 12).
    """
    with open(path, encoding="utf-8") as fixture:
        records = json.load(fixture)
    if not isinstance(records, list):
        raise ValueError(f"{path.name}: se esperaba una lista de casos.")

    problems = []
    for index, record in enumerate(records):
        case_id = record.get("case_id", f"#{index}") if isinstance(record, dict) else f"#{index}"
        problems += [f"{case_id}: {problem}" for problem in _case_problems(record)]
    if len(records) != EXPECTED_CASES:
        problems.append(f"se esperaban exactamente {EXPECTED_CASES} casos y hay {len(records)}")
    if problems:
        raise ValueError(f"{path.name} inválido: " + "; ".join(problems))

    for label, values in (
        ("case_id", [r["case_id"] for r in records]),
        ("inputs.incident_id", [r["inputs"]["incident_id"] for r in records]),
    ):
        repeated = sorted(v for v, n in Counter(values).items() if n > 1)
        if repeated:
            problems.append(f"{label} repetidos: {', '.join(repeated)}")
    for label, catalog, key in (
        ("severidades", VALID_SEVERITIES, "severity"),
        ("equipos", VALID_TEAMS, "recommended_team"),
    ):
        missing = sorted(set(catalog) - {r["expectations"][key] for r in records})
        if missing:
            problems.append(f"expectations.{key}: faltan {label} {', '.join(missing)}")
    if problems:
        raise ValueError(f"{path.name} inválido: " + "; ".join(problems))

    return [
        {
            "inputs": {key: r["inputs"][key] for key in _INPUT_KEYS},
            "expectations": {key: r["expectations"][key] for key in _EXPECTATION_KEYS},
        }
        for r in records
    ]


def case_ids_by_incident(path: Path = DATASET_PATH) -> dict[str, str]:
    """`incident_id` evaluado → `case_id` (las trazas de MLflow guardan el id evaluado)."""
    with open(path, encoding="utf-8") as fixture:
        return {r["inputs"]["incident_id"]: r["case_id"] for r in json.load(fixture)}


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- predicción y corridas -----------------------------------------------------------------


def _similar_context(incident_id: str, corpus: Mapping[str, SeedRecord]) -> dict:
    """Título y texto de un incidente similar, para que el juez verifique el fundamento."""
    record = corpus.get(incident_id)
    if record is None:
        return {"incident_id": incident_id, "title": "", "raw_text": UNKNOWN_SIMILAR_TEXT}
    return {
        "incident_id": incident_id,
        "title": record.incident.title,
        "raw_text": record.raw_text,
    }


def make_predict_fn(
    classifier: TriageClassifierPort,
    corpus: Mapping[str, SeedRecord],
    counter: Counter,
    fallback: Optional[TriageClassifierPort] = None,
) -> Callable[..., dict]:
    """`predict_fn(incident_id, raw_text)`: `mlflow.genai.evaluate` la llama con `**inputs`.

    Devuelve `asdict(TriageResult)` más `similar_incidents` (research.md, Decisión 3) y suma la
    `strategy` al `counter`. Si el clasificador lanza una excepción y hay `fallback`, el caso se
    puntúa con la respuesta de respaldo, como haría `IncidentService` (spec, Casos Límite).
    """

    @mlflow.trace(name="triage_incident")
    def predict_fn(incident_id: str, raw_text: str) -> dict:
        try:
            result = classifier.classify(incident_id, raw_text)
        except Exception as exc:  # noqa: BLE001 - un caso fallido no detiene la corrida
            if fallback is None:
                raise
            print(f"[triage-evals] {incident_id}: el clasificador falló ({exc}); se usa el respaldo.",
                  file=sys.stderr)
            result = fallback.classify(incident_id, raw_text)
        outputs = asdict(result)
        outputs["similar_incident_ids"] = list(outputs["similar_incident_ids"])
        outputs["similar_incidents"] = [
            _similar_context(similar_id, corpus) for similar_id in outputs["similar_incident_ids"]
        ]
        counter[outputs["strategy"]] += 1
        return outputs

    return predict_fn


def build_scorers(skip_judge: bool) -> list:
    """Los 3 scorers deterministas y, salvo `--skip-judge`, el juez `triage_rationale_quality`."""
    scorers: list = [severity_exact_match, team_exact_match, domain_contract_and_strategy]
    if not skip_judge:
        scorers.append(build_triage_rationale_judge())
    return scorers


def run_evaluation(
    run_name: str,
    classifier: TriageClassifierPort,
    params: dict[str, Any],
    data: list[dict],
    scorers: list,
    corpus: Mapping[str, SeedRecord],
    fallback: Optional[TriageClassifierPort] = None,
) -> dict[str, float]:
    """Una corrida nombrada: registra parámetros, evalúa y devuelve las métricas agregadas."""
    counter: Counter = Counter()
    with mlflow.start_run(run_name=run_name):
        mlflow.log_params(params)
        result = mlflow.genai.evaluate(
            data=data,
            predict_fn=make_predict_fn(classifier, corpus, counter, fallback),
            scorers=scorers,
        )
        fallback_count = counter[STRATEGY_FALLBACK]
        mlflow.log_metric(FALLBACK_COUNT_METRIC, fallback_count)
    breakdown = ", ".join(f"{name}={n}" for name, n in sorted(counter.items())) or "—"
    print(f"{run_name}: estrategias {breakdown}")
    return {**dict(result.metrics), FALLBACK_COUNT_METRIC: float(fallback_count)}


def _print_comparison(metrics_by_run: dict[str, dict[str, float]]) -> None:
    names = sorted({name for metrics in metrics_by_run.values() for name in metrics})
    runs = list(metrics_by_run)
    width = max([len("métrica"), *map(len, names)])
    print(f"\nResumen comparativo ({EXPERIMENT_NAME}):")
    print(f"{'métrica':<{width}}  " + "  ".join(f"{run:>24}" for run in runs))
    for name in names:
        cells = []
        for run in runs:
            value = metrics_by_run[run].get(name)
            cells.append(f"{value:>24.3f}" if isinstance(value, (int, float)) else f"{'—':>24}")
        print(f"{name:<{width}}  " + "  ".join(cells))


# --- auditoría humana del juez ---------------------------------------------------------------


@dataclass
class HumanAudit:
    """Calificaciones humanas `yes`/`no` de las 20 justificaciones de una ejecución con juez."""

    audited_at: Optional[str]
    runs: dict[str, str]
    labels: dict[tuple[str, str], Optional[str]]


@dataclass
class AgreementReport:
    """Concordancia del juez con la auditoría humana (data-model.md §6)."""

    audited_run_ids: dict[str, str]
    total: int
    labelled: int
    matches: int
    agreement: Optional[float]
    pending: list[str] = field(default_factory=list)
    trusted: bool = False


def load_human_audit(path: Path = AUDIT_PATH) -> Optional[HumanAudit]:
    """Lee la auditoría humana; `None` si el archivo no existe. `ValueError` si es inválida."""
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as fixture:
        raw = json.load(fixture)
    labels: dict[tuple[str, str], Optional[str]] = {}
    for entry in raw.get("labels", []):
        key = (entry["run_name"], entry["case_id"])
        human = entry.get("human")
        if human not in ("yes", "no", None):
            raise ValueError(f"{path.name}: {key[0]}/{key[1]} tiene human={human!r}; use yes, no o null.")
        labels[key] = human
    if len(labels) != AUDIT_LABELS:
        raise ValueError(
            f"{path.name}: se esperaban {AUDIT_LABELS} etiquetas únicas (10 casos × 2 corridas) "
            f"y hay {len(labels)}."
        )
    runs = {name: run_id for name, run_id in (raw.get("runs") or {}).items() if run_id}
    return HumanAudit(audited_at=raw.get("audited_at"), runs=runs, labels=labels)


def compute_judge_agreement(
    judge: Mapping[tuple[str, str], str],
    human: Mapping[tuple[str, str], Optional[str]],
    audited_run_ids: Optional[dict[str, str]] = None,
) -> AgreementReport:
    """Función pura: concordancia entre veredictos del juez y calificaciones humanas.

    Claves `(run_name, case_id)`. Sin porcentaje mientras haya etiquetas humanas `None` o casos
    sin veredicto del juez; el juez es confiable con al menos `AGREEMENT_THRESHOLD` aciertos.
    """
    pending, labelled, matches = [], 0, 0
    for key in sorted(human):
        label = f"{key[0]}/{key[1]}"
        if human[key] is None:
            pending.append(f"{label} (sin calificación humana)")
            continue
        labelled += 1
        if key not in judge:
            pending.append(f"{label} (sin veredicto del juez)")
        elif judge[key] == human[key]:
            matches += 1
    total = len(human)
    agreement = matches / total if total and not pending else None
    return AgreementReport(
        audited_run_ids=dict(audited_run_ids or {}),
        total=total,
        labelled=labelled,
        matches=matches,
        agreement=agreement,
        pending=pending,
        trusted=agreement is not None and matches >= AGREEMENT_THRESHOLD,
    )


def format_agreement(report: Optional[AgreementReport]) -> str:
    """Texto de la concordancia para la consola."""
    if report is None:
        return (
            "Concordancia del juez: sin auditoría humana; triage_rationale_quality es solo "
            "informativo y no debe usarse como criterio de aceptación."
        )
    runs = ", ".join(f"{name}={run_id}" for name, run_id in sorted(report.audited_run_ids.items()))
    header = f"Concordancia del juez (auditoría de {runs or 'corridas sin registrar'}):"
    if report.agreement is None:
        lines = [f"{header} pendiente; faltan {len(report.pending)} de {report.total}:"]
        return "\n".join(lines + [f"  - {item}" for item in report.pending])
    summary = f"{header} {report.agreement:.0%} ({report.matches}/{report.total})."
    if report.trusted:
        return summary
    return (
        f"{summary}\nADVERTENCIA: concordancia menor que {AGREEMENT_THRESHOLD}/{report.total}; "
        "el juez no debe usarse como criterio de aceptación."
    )


def collect_judge_verdicts(runs: Mapping[str, str]) -> dict[tuple[str, str], str]:
    """Veredictos `triage_rationale_quality` de las corridas auditadas, por `(run_name, case_id)`."""
    from evals.inspect_eval import RunReport, collect_run_report

    experiment = mlflow.get_experiment_by_name(EXPERIMENT_NAME)
    if experiment is None:
        return {}
    case_ids = case_ids_by_incident()
    verdicts: dict[tuple[str, str], str] = {}
    for run_name, run_id in runs.items():
        report = collect_run_report(
            experiment.experiment_id, RunReport(run_name, run_id, start_time="", metrics={})
        )
        for case in report.cases:
            for feedback in case.feedbacks:
                if feedback.name == "triage_rationale_quality" and feedback.value in ("yes", "no"):
                    verdicts[(run_name, case_ids.get(case.incident_id, case.incident_id))] = (
                        feedback.value
                    )
    return verdicts


def latest_audit_report(path: Path = AUDIT_PATH) -> Optional[AgreementReport]:
    """Concordancia de la última auditoría humana registrada, o `None` si no existe."""
    audit = load_human_audit(path)
    if audit is None:
        return None
    judge = collect_judge_verdicts(audit.runs) if audit.runs else {}
    return compute_judge_agreement(judge, audit.labels, audit.runs)


def _run_audit(path: Path) -> int:
    """`--audit`: solo calcula la concordancia; no abre corridas ni exige credenciales."""
    tracking_uri = os.environ.get("MLFLOW_TRACKING_URI") or DEFAULT_TRACKING_URI
    try:
        mlflow.set_tracking_uri(tracking_uri)
        print(format_agreement(latest_audit_report(path)))
    except ValueError as exc:
        print(f"Auditoría humana inválida: {exc}", file=sys.stderr)
        return 1
    except (MlflowException, OSError) as exc:
        print(_mlflow_unavailable(tracking_uri, exc), file=sys.stderr)
        return 1
    return 0


# --- punto de entrada ----------------------------------------------------------------------


def _mlflow_unavailable(tracking_uri: str, exc: Exception) -> str:
    return (
        f"No se pudo conectar al servidor MLflow en {tracking_uri} ({exc}). "
        "¿Está levantado? docker compose --profile eval up -d mlflow"
    )


def main(argv: Optional[list[str]] = None) -> int:
    """Valida el entorno, prepara `db-eval`, ejecuta ambas corridas e imprime la comparación.

    Cualquier falla previa a la primera corrida termina con código 1 sin registrar corridas
    (research.md, Decisión 5).
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--skip-judge",
        action="store_true",
        help="Ejecución rápida: solo los 3 scorers deterministas, sin el juez LLM.",
    )
    parser.add_argument(
        "--audit",
        nargs="?",
        type=Path,
        const=AUDIT_PATH,
        default=None,
        help="Solo calcula la concordancia del juez con la auditoría humana (sin corridas).",
    )
    args = parser.parse_args(argv)
    if args.audit is not None:
        return _run_audit(args.audit)

    # 1. Golden Dataset.
    try:
        data = load_triage_dataset()
    except ValueError as exc:
        print(f"Golden Dataset inválido: {exc}", file=sys.stderr)
        return 1

    # 2. Variables obligatorias.
    missing = [name for name in _REQUIRED_ENV if not os.environ.get(name)]
    if missing:
        print(f"Faltan variables de entorno: {', '.join(missing)}", file=sys.stderr)
        return 1

    # 3. Guarda de la base de evaluación (nunca la base operativa `db`).
    try:
        eval_dsn = resolve_eval_database_url()
    except UnsafeEvalDatabaseError as exc:
        print(f"EVAL_DATABASE_URL insegura: {exc}", file=sys.stderr)
        return 1

    # 4. Servidor de seguimiento.
    tracking_uri = os.environ.get("MLFLOW_TRACKING_URI") or DEFAULT_TRACKING_URI
    try:
        mlflow.set_tracking_uri(tracking_uri)
        mlflow.set_experiment(EXPERIMENT_NAME)
    except (MlflowException, OSError) as exc:
        print(_mlflow_unavailable(tracking_uri, exc), file=sys.stderr)
        return 1

    # 5. Entorno aislado `db-eval` y memoria semántica del agente.
    try:
        seeded = prepare_eval_environment()
        store = PgVectorIncidentSemanticStore(dsn=eval_dsn)
    except UnsafeEvalDatabaseError as exc:
        print(f"EVAL_DATABASE_URL insegura: {exc}", file=sys.stderr)
        return 1
    except psycopg.OperationalError as exc:
        print(
            f"No se pudo conectar a db-eval ({exc}). "
            "¿Está levantado? docker compose --profile eval up -d db-eval",
            file=sys.stderr,
        )
        return 1
    print(f"db-eval sembrado con {len(seeded)} incidentes canónicos.")

    corpus = {record.incident.incident_id: record for record in load_seed_corpus()}
    scorers = build_scorers(args.skip_judge)
    base_params = {
        "dataset": DATASET_PATH.name,
        "dataset_sha256": _file_sha256(DATASET_PATH),
        "n_cases": len(data),
        "corpus_size": len(seeded),
        "judge_model": "skipped" if args.skip_judge else f"gemini:/{resolve_judge_model()}",
    }

    try:
        metrics_by_run = {
            RUN_BASELINE: run_evaluation(
                RUN_BASELINE,
                RuleBasedTriageClassifier(strategy=STRATEGY_BASELINE),
                {
                    **base_params,
                    "classifier": "RuleBasedTriageClassifier",
                    "classifier_strategy": STRATEGY_BASELINE,
                },
                data,
                scorers,
                corpus,
            )
        }
        fallback = RuleBasedTriageClassifier(strategy=STRATEGY_FALLBACK)
        agent = LangGraphTriageAgent(semantic_search=store, fallback=fallback)
        metrics_by_run[RUN_AGENT] = run_evaluation(
            RUN_AGENT,
            agent,
            {
                **base_params,
                "classifier": "LangGraphTriageAgent",
                "classifier_strategy": EXPECTED_AGENT_STRATEGY,
                "gemini_model": os.environ.get("GEMINI_MODEL") or _DEFAULT_LLM_MODEL,
            },
            data,
            scorers,
            corpus,
            fallback=fallback,
        )
    finally:
        store.close()

    _print_comparison(metrics_by_run)
    if not args.skip_judge:
        try:
            print("\n" + format_agreement(latest_audit_report(AUDIT_PATH)))
        except (ValueError, MlflowException, OSError) as exc:
            print(f"\nNo se pudo calcular la concordancia del juez: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
