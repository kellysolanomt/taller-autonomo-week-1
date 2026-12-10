"""Evaluación del agente de triaje de Semana 4 (spec 006, `evals/`), 100 % offline.

Sin Gemini, Docker ni servidor MLflow: `mlflow` se sustituye por `FakeMlflow` dentro de
`evals.run_triage_eval`, `prepare_eval_environment` y el almacén pgvector son dobles, el agente
es un `FakeClassifier` y el juez solo se construye (con los sockets bloqueados). Hay una función
`test_bdd_*` por escenario de `specs/006-triage-agent-evals/spec.md`.
"""

import hashlib
import json
import socket
from collections import Counter
from pathlib import Path
from typing import Optional

import psycopg
import pytest
from mlflow.entities import Feedback
from mlflow.exceptions import MlflowException

import evals.run_triage_eval as runner
from evals.inspect_eval import _STRUCTURED_KEYS
from evals.run_triage_eval import (
    AGREEMENT_THRESHOLD,
    DATASET_PATH,
    EXPERIMENT_NAME,
    FALLBACK_COUNT_METRIC,
    RUN_AGENT,
    RUN_BASELINE,
    build_scorers,
    compute_judge_agreement,
    format_agreement,
    load_human_audit,
    load_triage_dataset,
    make_predict_fn,
    run_evaluation,
)
from evals.scorers import (
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from evals.seed_corpus import load_seed_corpus
from src.adapters.outbound.langgraph_triage_agent import RuleBasedTriageClassifier
from src.domain.models import TriageResult

EVAL_URL = "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval"
OPERATIONAL_URL = "postgresql://incidentops:incidentops@localhost:5432/incidentops"
SRC_DIR = Path(__file__).resolve().parent.parent / "src"
DETERMINISTIC_METRICS = (
    "severity_exact_match/mean",
    "team_exact_match/mean",
    "domain_contract_and_strategy/mean",
)
JUDGE_NAME = "triage_rationale_quality"


# --- dobles y fixtures -----------------------------------------------------------------------


class FakeClassifier:
    """Doble de `TriageClassifierPort`: responde según `incident_id` y registra las llamadas."""

    def __init__(
        self,
        answers: Optional[dict[str, tuple[str, str]]] = None,
        strategy: str = "langgraph_agent",
        fallback_ids: frozenset[str] = frozenset(),
        similar: Optional[dict[str, tuple[str, ...]]] = None,
        failing_ids: frozenset[str] = frozenset(),
    ) -> None:
        self.answers = answers or {}
        self.strategy = strategy
        self.fallback_ids = fallback_ids
        self.similar = similar or {}
        self.failing_ids = failing_ids
        self.calls: list[str] = []

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        self.calls.append(incident_id)
        if incident_id in self.failing_ids:
            raise RuntimeError("fallo simulado del agente")
        severity, team = self.answers.get(incident_id, ("P2", "Backend-Core"))
        strategy = "heuristic_fallback" if incident_id in self.fallback_ids else self.strategy
        return TriageResult(
            incident_id=incident_id,
            severity=severity,
            component="payments-gateway",
            rationale=f"Justificación simulada para {incident_id}.",
            recommended_team=team,
            duplicate_group_key="payments-gateway:outage",
            strategy=strategy,
            similar_incident_ids=self.similar.get(incident_id, ()),
        )


class _FakeRunContext:
    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False


class _FakeEvalResult:
    def __init__(self, metrics: dict[str, float]) -> None:
        self.metrics = metrics


class _FakeGenai:
    """`mlflow.genai.evaluate` en memoria: aplica los scorers deterministas, nunca el juez."""

    def __init__(self, parent: "FakeMlflow") -> None:
        self.parent = parent

    def evaluate(self, data, predict_fn, scorers):
        values: dict[str, list[int]] = {}
        evaluated = []
        for record in data:
            outputs = predict_fn(**record["inputs"])
            evaluated.append(record["inputs"]["incident_id"])
            self.parent.outputs.append(outputs)
            for current in scorers:
                if current.name == JUDGE_NAME:
                    self.parent.judges_seen.append(current)
                    continue
                feedback = current(outputs=outputs, expectations=record["expectations"])
                values.setdefault(current.name, []).append(1 if feedback.value == "yes" else 0)
        self.parent.evaluated[self.parent.current_run] = evaluated
        return _FakeEvalResult({f"{n}/mean": sum(v) / len(v) for n, v in values.items()})


class FakeMlflow:
    """Sustituye al módulo `mlflow` dentro de `evals.run_triage_eval`."""

    def __init__(self, fail_set_experiment: bool = False) -> None:
        self.fail_set_experiment = fail_set_experiment
        self.tracking_uri: Optional[str] = None
        self.experiment: Optional[str] = None
        self.runs: list[str] = []
        self.current_run: Optional[str] = None
        self.params: dict[str, dict] = {}
        self.logged_metrics: dict[str, dict[str, float]] = {}
        self.evaluated: dict[str, list[str]] = {}
        self.outputs: list[dict] = []
        self.judges_seen: list = []
        self.genai = _FakeGenai(self)

    def set_tracking_uri(self, uri: str) -> None:
        self.tracking_uri = uri

    def set_experiment(self, name: str) -> None:
        if self.fail_set_experiment:
            raise MlflowException("Connection refused")
        self.experiment = name

    def start_run(self, run_name: str):
        self.runs.append(run_name)
        self.current_run = run_name
        return _FakeRunContext()

    def log_params(self, params: dict) -> None:
        self.params[self.current_run] = dict(params)

    def log_metric(self, name: str, value: float) -> None:
        self.logged_metrics.setdefault(self.current_run, {})[name] = value

    def trace(self, name: str):
        return lambda fn: fn

    def get_experiment_by_name(self, name: str):
        return None


class FakeStore:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.closed = False

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _entorno_aislado(monkeypatch):
    """Variables de entorno controladas; `mlflow` real no se usa para corridas ni trazas.

    `evals.run_triage_eval.mlflow` se sustituye por `FakeMlflow` en cada prueba que ejecuta el
    runner; no se fija `MLFLOW_TRACKING_URI`, porque la cola asíncrona de trazas de MLflow lo
    resuelve al cerrar el proceso, cuando la variable temporal ya no existe, y crearía `mlruns/`.
    """
    monkeypatch.delenv("GEMINI_JUDGE_MODEL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture
def no_network(monkeypatch):
    """Cualquier intento de abrir una conexión de red hace fallar la prueba."""

    def _blocked(*args, **kwargs):
        raise AssertionError("La prueba intentó una llamada de red.")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


@pytest.fixture
def harness(monkeypatch, tmp_path):
    """Cablea `main()` con dobles: MLflow, `db-eval`, pgvector y el agente."""
    fake = FakeMlflow()
    state = {"prepare_calls": 0, "agents": [], "stores": []}
    agent = FakeClassifier(
        answers={"INC-1001": ("P0", "Backend-Core"), "TRIAGE-09": ("P0", "Backend-Core")},
        similar={"TRIAGE-09": ("INC-1001",)},
    )

    def fake_prepare():
        state["prepare_calls"] += 1
        return [f"INC-{n}" for n in range(1, 9)]

    def fake_store(dsn):
        store = FakeStore(dsn)
        state["stores"].append(store)
        return store

    def fake_agent(semantic_search, fallback):
        state["agents"].append((semantic_search, fallback))
        return agent

    monkeypatch.setattr(runner, "mlflow", fake)
    monkeypatch.setattr(runner, "prepare_eval_environment", fake_prepare)
    monkeypatch.setattr(runner, "PgVectorIncidentSemanticStore", fake_store)
    monkeypatch.setattr(runner, "LangGraphTriageAgent", fake_agent)
    monkeypatch.setattr(runner, "AUDIT_PATH", tmp_path / "sin_auditoria.json")
    monkeypatch.setenv("GEMINI_API_KEY", "clave-de-prueba")
    monkeypatch.setenv("EVAL_DATABASE_URL", EVAL_URL)
    state["mlflow"] = fake
    state["agent"] = agent
    return state


def src_tree_digest() -> str:
    """SHA-256 del contenido y las rutas de todos los archivos de `src/`."""
    digest = hashlib.sha256()
    for path in sorted(p for p in SRC_DIR.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        digest.update(path.relative_to(SRC_DIR).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _expectations(case_id: str) -> dict:
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    return next(r["expectations"] for r in raw if r["case_id"] == case_id)


def _outputs(severity="P0", team="Backend-Core", strategy="langgraph_agent") -> dict:
    return {"severity": severity, "recommended_team": team, "strategy": strategy}


def _write_dataset(tmp_path: Path, mutate) -> Path:
    records = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    mutate(records)
    path = tmp_path / "triage_golden.json"
    path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    return path


# --- Historia 1: comparar ambos motores --------------------------------------------------------


def test_bdd_ambos_motores_se_evaluan_sobre_el_mismo_conjunto(harness, capsys):
    """
    Given el conjunto de referencia con los 10 casos y el entorno de evaluación disponible,
    When se ejecuta la evaluación de triaje,
    Then se registran "triage_rules_baseline" y "triage_langgraph_agent" en
    "incidentops-triage-evals" sobre los mismos casos, el resumen muestra las 3 métricas
    deterministas, el corpus se prepara en "db-eval", "src/" no cambia y el código es 0.
    """
    before = src_tree_digest()

    exit_code = runner.main(["--skip-judge"])

    fake = harness["mlflow"]
    assert exit_code == 0
    assert fake.experiment == EXPERIMENT_NAME
    assert fake.runs == [RUN_BASELINE, RUN_AGENT]
    assert len(fake.evaluated[RUN_BASELINE]) == 10
    assert fake.evaluated[RUN_BASELINE] == fake.evaluated[RUN_AGENT]
    assert harness["prepare_calls"] == 1
    assert harness["stores"][0].dsn == EVAL_URL
    assert harness["stores"][0].closed
    out = capsys.readouterr().out
    for metric in DETERMINISTIC_METRICS:
        assert metric in out
    assert src_tree_digest() == before


def test_bdd_severidad_y_equipo_se_puntuan_contra_lo_esperado():
    """
    Given el caso "TRIAGE-02" (cuenta bloqueada que pide acceso "hoy mismo"), esperado P2 /
    Security-IAM,
    When un motor lo clasifica P1 / Backend-Core,
    Then "severity_exact_match" y "team_exact_match" son "no"; y con P2 / Security-IAM, "yes".
    """
    expectations = _expectations("TRIAGE-02")

    wrong = _outputs("P1", "Backend-Core")
    right = _outputs("P2", "Security-IAM")

    assert severity_exact_match(outputs=wrong, expectations=expectations).value == "no"
    assert team_exact_match(outputs=wrong, expectations=expectations).value == "no"
    assert severity_exact_match(outputs=right, expectations=expectations).value == "yes"
    assert team_exact_match(outputs=right, expectations=expectations).value == "yes"


def test_bdd_metricas_deterministas_reproducibles():
    """
    Given el conjunto de referencia sin cambios,
    When se evalúa dos veces el motor por reglas sin juez,
    Then las 3 métricas deterministas son idénticas en ambas ejecuciones.
    """
    data = load_triage_dataset()
    baseline = RuleBasedTriageClassifier(strategy="heuristic_baseline")
    scorers = (severity_exact_match, team_exact_match, domain_contract_and_strategy)

    def run_once() -> list[tuple[str, ...]]:
        rows = []
        for record in data:
            result = baseline.classify(**record["inputs"])
            outputs = _outputs(result.severity, result.recommended_team, result.strategy)
            rows.append(
                tuple(s(outputs=outputs, expectations=record["expectations"]).value for s in scorers)
            )
        return rows

    assert run_once() == run_once()


def test_bdd_conjunto_de_referencia_valido_y_con_cobertura(tmp_path):
    """
    Given el conjunto de referencia versionado,
    When se valida su estructura,
    Then tiene 10 casos únicos TRIAGE-01…TRIAGE-10 con todos los campos, cubre P0–P3 y los 4
    equipos, y un caso con severidad fuera de catálogo impide arrancar nombrando caso y campo.
    """
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    data = load_triage_dataset()

    assert [r["case_id"] for r in raw] == [f"TRIAGE-{n:02d}" for n in range(1, 11)]
    assert len(data) == 10
    for record in data:
        assert set(record["inputs"]) == {"incident_id", "raw_text"}
        assert record["expectations"]["expected_agent_strategy"] == "langgraph_agent"
    assert {r["expectations"]["severity"] for r in data} == {"P0", "P1", "P2", "P3"}
    assert {r["expectations"]["recommended_team"] for r in data} == {
        "Backend-Core",
        "Platform-SRE",
        "Data-DBA",
        "Security-IAM",
    }

    def break_severity(records):
        records[3]["expectations"]["severity"] = "P4"

    with pytest.raises(ValueError, match=r"TRIAGE-04: expectations\.severity"):
        load_triage_dataset(_write_dataset(tmp_path, break_severity))


# --- Historia 2: contrato y respaldos encubiertos ------------------------------------------------


def test_bdd_respuesta_fuera_de_contrato_se_penaliza():
    """
    Given el caso "TRIAGE-01" con estrategia esperada "langgraph_agent",
    When la respuesta trae un equipo fuera de catálogo o una severidad "P4",
    Then "domain_contract_and_strategy" es "no"; y con P0 / Backend-Core / langgraph_agent, "yes".
    """
    expectations = _expectations("TRIAGE-01")

    bad_team = domain_contract_and_strategy(
        outputs=_outputs(team="Frontend-Web"), expectations=expectations
    )
    bad_severity = domain_contract_and_strategy(
        outputs=_outputs(severity="P4"), expectations=expectations
    )
    valid = domain_contract_and_strategy(outputs=_outputs(), expectations=expectations)

    assert bad_team.value == "no"
    assert "Frontend-Web" in bad_team.rationale
    assert bad_severity.value == "no"
    assert "P4" in bad_severity.rationale
    assert valid.value == "yes"


def test_bdd_caso_no_resuelto_por_el_agente_no_cumple_estrategia(monkeypatch):
    """
    Given casos con estrategia esperada "langgraph_agent",
    When el agente responde "heuristic_fallback" en algunos y la línea base "heuristic_baseline",
    Then esos casos puntúan "no", la corrida informa cuántos usaron el respaldo y la línea base
    puntúa "no" en los 10 casos.
    """
    expectations = _expectations("TRIAGE-01")
    fallback_feedback = domain_contract_and_strategy(
        outputs=_outputs(strategy="heuristic_fallback"), expectations=expectations
    )
    assert fallback_feedback.value == "no"
    assert "degradación silenciosa" in fallback_feedback.rationale

    fake = FakeMlflow()
    monkeypatch.setattr(runner, "mlflow", fake)
    data = load_triage_dataset()
    corpus = {r.incident.incident_id: r for r in load_seed_corpus()}
    agent = FakeClassifier(fallback_ids=frozenset({"INC-1002", "TRIAGE-10"}))

    metrics = run_evaluation(RUN_AGENT, agent, {}, data, build_scorers(True), corpus)

    assert metrics[FALLBACK_COUNT_METRIC] == 2
    assert fake.logged_metrics[RUN_AGENT][FALLBACK_COUNT_METRIC] == 2

    baseline = RuleBasedTriageClassifier(strategy="heuristic_baseline")
    for record in data:
        result = baseline.classify(**record["inputs"])
        feedback = domain_contract_and_strategy(
            outputs=_outputs(result.severity, result.recommended_team, result.strategy),
            expectations=record["expectations"],
        )
        assert feedback.value == "no"
        assert "heuristic_baseline" in feedback.rationale


# --- Historia 4: evaluar sin riesgo para la operación ----------------------------------------------


def test_bdd_rechaza_ejecutar_contra_la_base_operativa(harness, monkeypatch, capsys):
    """
    Given "EVAL_DATABASE_URL" apunta a la base operativa "incidentops",
    When se ejecuta la evaluación de triaje,
    Then termina con código distinto de 0, el error dice que la base es insegura, no se toca
    ninguna base y no se registra ninguna corrida.
    """
    monkeypatch.setenv("EVAL_DATABASE_URL", OPERATIONAL_URL)

    exit_code = runner.main(["--skip-judge"])

    assert exit_code != 0
    assert "insegura" in capsys.readouterr().err
    assert harness["prepare_calls"] == 0
    assert harness["mlflow"].runs == []


@pytest.mark.parametrize(
    ("caido", "hint"),
    [("mlflow", "--profile eval up -d mlflow"), ("db-eval", "--profile eval up -d db-eval")],
)
def test_bdd_entorno_de_evaluacion_no_disponible(harness, monkeypatch, capsys, caido, hint):
    """
    Given el servidor de seguimiento o la base de evaluación dedicada no responden,
    When se ejecuta la evaluación de triaje,
    Then termina con código distinto de 0, el mensaje dice qué servicio falta y cómo levantar el
    perfil "eval", y no queda ninguna corrida registrada.
    """
    if caido == "mlflow":
        harness["mlflow"].fail_set_experiment = True
    else:

        def unavailable():
            raise psycopg.OperationalError("connection refused")

        monkeypatch.setattr(runner, "prepare_eval_environment", unavailable)

    exit_code = runner.main(["--skip-judge"])

    assert exit_code != 0
    assert hint in capsys.readouterr().err
    assert harness["mlflow"].runs == []


def test_bdd_falta_la_credencial_del_proveedor(harness, monkeypatch, capsys):
    """
    Given no está definida "GEMINI_API_KEY",
    When se ejecuta la evaluación de triaje,
    Then termina con código distinto de 0 antes de clasificar ningún caso y lista la variable.
    """
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    exit_code = runner.main([])

    assert exit_code != 0
    assert "GEMINI_API_KEY" in capsys.readouterr().err
    assert harness["prepare_calls"] == 0
    assert harness["agents"] == []
    assert harness["agent"].calls == []
    assert harness["mlflow"].experiment is None


# --- Historia 3: juez y auditoría humana ----------------------------------------------------------


def test_bdd_juez_se_construye_sin_conexion(no_network, monkeypatch):
    """
    Given "GEMINI_JUDGE_MODEL" vale "gemini-x-test" y no hay red ni credencial,
    When se construye el juez "triage_rationale_quality",
    Then usa "gemini:/gemini-x-test" con veredictos yes/no; un modelo explícito gana a la
    variable; sin ninguno usa "gemini:/gemini-2.5-flash"; y no se hace ninguna llamada de red.
    """
    monkeypatch.setenv("GEMINI_JUDGE_MODEL", "gemini-x-test")
    judge = build_triage_rationale_judge()
    assert judge.name == JUDGE_NAME
    assert judge.model == "gemini:/gemini-x-test"
    assert judge.aggregations == ["mean"]

    assert build_triage_rationale_judge(judge_model="gemini-otro").model == "gemini:/gemini-otro"

    monkeypatch.delenv("GEMINI_JUDGE_MODEL")
    assert build_triage_rationale_judge().model == "gemini:/gemini-2.5-flash"


def test_bdd_juez_califica_con_el_modelo_configurado(harness, no_network, monkeypatch):
    """
    Given el modelo de juez por defecto,
    When se ejecuta la evaluación de triaje con juez,
    Then el juez participa en ambas corridas, sus instrucciones exigen "no" ante datos
    inventados o palabras de urgencia, recibe el texto de los similares y cada corrida registra
    "gemini:/gemini-2.5-flash".
    """
    judges = [s for s in build_scorers(skip_judge=False) if s.name == JUDGE_NAME]
    assert len(judges) == 1
    instructions = judges[0].instructions
    assert "{{ inputs }}" in instructions
    assert "{{ outputs }}" in instructions
    assert "{{ expectations }}" not in instructions
    assert "alucinaciones" in instructions
    assert "hoy mismo" in instructions

    exit_code = runner.main([])

    fake = harness["mlflow"]
    assert exit_code == 0
    assert len(fake.judges_seen) == 20  # 10 casos × 2 corridas
    for run_name in (RUN_BASELINE, RUN_AGENT):
        assert fake.params[run_name]["judge_model"] == "gemini:/gemini-2.5-flash"
    triage_09 = next(
        o
        for o in fake.outputs
        if o["incident_id"] == "TRIAGE-09" and o["strategy"] == "langgraph_agent"
    )
    assert triage_09["similar_incident_ids"] == ["INC-1001"]
    assert triage_09["similar_incidents"][0]["incident_id"] == "INC-1001"
    assert "502" in triage_09["similar_incidents"][0]["raw_text"]


def test_bdd_evaluacion_solo_determinista_con_skip_judge(harness, monkeypatch, capsys):
    """
    Given se pide la evaluación con "--skip-judge",
    When se ejecuta la evaluación de triaje,
    Then ninguna corrida tiene "triage_rationale_quality", el juez figura como "skipped" y no se
    construye ni se llama al juez.
    """

    def judge_forbidden(*args, **kwargs):
        raise AssertionError("No debe construirse el juez con --skip-judge.")

    monkeypatch.setattr(runner, "build_triage_rationale_judge", judge_forbidden)

    exit_code = runner.main(["--skip-judge"])

    fake = harness["mlflow"]
    assert exit_code == 0
    assert fake.judges_seen == []
    assert all(fake.params[run]["judge_model"] == "skipped" for run in (RUN_BASELINE, RUN_AGENT))
    assert JUDGE_NAME not in capsys.readouterr().out


def _labels(n_matches: int) -> tuple[dict, dict]:
    keys = [(run, f"TRIAGE-{n:02d}") for run in (RUN_BASELINE, RUN_AGENT) for n in range(1, 11)]
    judge = {key: "yes" for key in keys}
    human = {key: ("yes" if i < n_matches else "no") for i, key in enumerate(keys)}
    return judge, human


def test_bdd_concordancia_del_juez_con_el_juicio_humano(harness, capsys):
    """
    Given una ejecución con juez cuyas 20 justificaciones tienen calificación humana yes/no,
    When se genera el informe de concordancia,
    Then muestra el porcentaje sobre 20 y advierte si es menor que 80 %; con etiquetas pendientes
    no hay porcentaje; y sin auditoría la ejecución informa "sin auditoría humana".
    """
    judge, human = _labels(17)
    report = compute_judge_agreement(judge, human)
    assert report.agreement == pytest.approx(0.85)
    assert report.trusted
    assert "ADVERTENCIA" not in format_agreement(report)

    judge, human = _labels(15)
    report = compute_judge_agreement(judge, human)
    assert report.matches == 15 < AGREEMENT_THRESHOLD
    assert not report.trusted
    assert "ADVERTENCIA" in format_agreement(report)

    human[(RUN_AGENT, "TRIAGE-05")] = None
    report = compute_judge_agreement(judge, human)
    assert report.agreement is None
    assert any("triage_langgraph_agent/TRIAGE-05" in item for item in report.pending)

    assert runner.main([]) == 0
    assert "sin auditoría humana" in capsys.readouterr().out


# --- pruebas de soporte ----------------------------------------------------------------------------


def test_dataset_exige_el_incidente_de_origen_como_identificador(tmp_path):
    def use_case_id(records):
        records[0]["inputs"]["incident_id"] = "TRIAGE-01"

    with pytest.raises(ValueError, match=r"TRIAGE-01: inputs\.incident_id: debe ser 'INC-1001'"):
        load_triage_dataset(_write_dataset(tmp_path, use_case_id))


def test_dataset_rechaza_categoria_invalida_y_texto_vacio(tmp_path):
    def break_case(records):
        records[1]["category"] = "otra"
        records[2]["inputs"]["raw_text"] = "   "

    with pytest.raises(ValueError) as error:
        load_triage_dataset(_write_dataset(tmp_path, break_case))
    assert "TRIAGE-02: category" in str(error.value)
    assert "TRIAGE-03: inputs.raw_text: vacío" in str(error.value)


def test_dataset_rechaza_identificadores_repetidos(tmp_path):
    def duplicate(records):
        records[9]["case_id"] = "TRIAGE-09"

    with pytest.raises(ValueError, match="case_id repetidos: TRIAGE-09"):
        load_triage_dataset(_write_dataset(tmp_path, duplicate))


def test_textos_de_semana_1_se_copian_literalmente():
    samples = {
        r["id"]: r["raw_text"]
        for r in json.loads((DATASET_PATH.parents[2] / "data" / "sample_incidents.json").read_text(encoding="utf-8"))
    }
    for record in load_triage_dataset():
        incident_id = record["inputs"]["incident_id"]
        if incident_id in samples:
            assert record["inputs"]["raw_text"] == samples[incident_id]


@pytest.mark.parametrize("scorer_fn", [severity_exact_match, team_exact_match, domain_contract_and_strategy])
def test_campo_ausente_puntua_no_sin_excepcion(scorer_fn):
    feedback = scorer_fn(outputs={}, expectations=_expectations("TRIAGE-01"))
    assert isinstance(feedback, Feedback)
    assert feedback.value == "no"
    assert "falta" in feedback.rationale or "no trae" in feedback.rationale


def test_predict_fn_usa_el_respaldo_si_el_clasificador_falla(monkeypatch):
    monkeypatch.setattr(runner, "mlflow", FakeMlflow())
    counter: Counter = Counter()
    fallback = RuleBasedTriageClassifier(strategy="heuristic_fallback")
    predict_fn = make_predict_fn(
        FakeClassifier(failing_ids=frozenset({"INC-1001"})), {}, counter, fallback
    )

    outputs = predict_fn(incident_id="INC-1001", raw_text="El gateway de pagos devuelve HTTP 502.")

    assert outputs["strategy"] == "heuristic_fallback"
    assert outputs["similar_incidents"] == []
    assert counter == Counter({"heuristic_fallback": 1})


def test_predict_fn_marca_similares_fuera_del_corpus(monkeypatch):
    monkeypatch.setattr(runner, "mlflow", FakeMlflow())
    predict_fn = make_predict_fn(
        FakeClassifier(similar={"TRIAGE-10": ("INC-9999",)}), {}, Counter()
    )

    outputs = predict_fn(incident_id="TRIAGE-10", raw_text="Ingress con timeouts.")

    assert outputs["similar_incidents"][0]["raw_text"] == runner.UNKNOWN_SIMILAR_TEXT


def test_auditoria_sin_calificar_queda_pendiente(tmp_path):
    labels = [
        {"run_name": run, "case_id": f"TRIAGE-{n:02d}", "human": None}
        for run in (RUN_BASELINE, RUN_AGENT)
        for n in range(1, 11)
    ]
    path = tmp_path / "triage_human_audit.json"
    path.write_text(json.dumps({"audited_at": None, "runs": {}, "labels": labels}), encoding="utf-8")

    audit = load_human_audit(path)
    report = compute_judge_agreement({}, audit.labels, audit.runs)

    assert len(audit.labels) == 20
    assert report.agreement is None
    assert len(report.pending) == 20


def test_auditoria_versionada_es_valida():
    audit = load_human_audit()
    assert audit is not None
    assert len(audit.labels) == 20


def test_audit_sin_archivo_no_abre_corridas_ni_exige_credenciales(monkeypatch, tmp_path, capsys):
    fake = FakeMlflow()
    monkeypatch.setattr(runner, "mlflow", fake)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("EVAL_DATABASE_URL", raising=False)

    exit_code = runner.main(["--audit", str(tmp_path / "no_existe.json")])

    assert exit_code == 0
    assert fake.runs == []
    assert "sin auditoría humana" in capsys.readouterr().out


def test_informe_caso_por_caso_muestra_campos_de_triaje():
    for key in ("severity", "recommended_team", "similar_incident_ids", "strategy"):
        assert key in _STRUCTURED_KEYS
