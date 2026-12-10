"""Evalúa la detección de duplicados en MLflow 3: baseline heurístico vs. agente LangGraph.

Siembra el corpus canónico en `db-eval` (`prepare_eval_environment()`, nunca la base `db`),
ejecuta `evals/datasets/dedup_golden.json` contra ambos detectores en dos corridas
nombradas del experimento `incidentops-dedup-evals` e imprime la comparación de métricas.

Ejecutar: `uv run --env-file .env python -m evals.run_dedup_eval [--skip-judge]`.
"""

import argparse
import json
import os
import sys
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any, Optional

import mlflow
import psycopg

from evals.scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.scorers.dedup_scorers import (
    DEFAULT_JUDGE_MODEL,
    EXPECTED_AGENT,
    STRATEGY_LLM_VERIFIED,
)
from evals.seed_corpus import (
    UnsafeEvalDatabaseError,
    prepare_eval_environment,
    resolve_eval_database_url,
)
from src.adapters.outbound.factory import create_repository
from src.adapters.outbound.langgraph_duplicate_detector import (
    _DEFAULT_LLM_MODEL,
    _MIN_SIMILARITY,
    HeuristicDuplicateDetector,
    LangGraphDuplicateDetector,
)
from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore
from src.application.ports import DuplicateDetectorPort

EXPERIMENT_NAME = "incidentops-dedup-evals"
DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "dedup_golden.json"
RUN_HEURISTIC = "dedup_heuristic_baseline"
RUN_AGENT = "dedup_langgraph_agent"
DEFAULT_TRACKING_URI = "http://localhost:5000"

_INPUT_KEYS = ("incident_id", "title", "raw_text", "duplicate_group_key")
_EXPECTATION_KEYS = ("is_duplicate", "duplicate_of")


def load_dedup_dataset(path: Path = DATASET_PATH) -> list[dict]:
    """Carga el golden set como `[{"inputs": ..., "expectations": ...}, ...]`."""
    with open(path, encoding="utf-8") as fixture:
        records = json.load(fixture)
    for index, record in enumerate(records):
        inputs = record.get("inputs", {})
        problems = []
        missing = [k for k in _INPUT_KEYS if k not in inputs]
        missing += [k for k in _EXPECTATION_KEYS if k not in record.get("expectations", {})]
        if missing:
            problems.append(f"faltan {', '.join(missing)}")
        # `predict_fn(**inputs)` solo acepta las 4 llaves: una extra lanzaría TypeError.
        extra = sorted(set(inputs) - set(_INPUT_KEYS))
        if extra:
            problems.append(f"sobran en inputs {', '.join(extra)}")
        if problems:
            raise ValueError(f"Caso #{index} de {path.name} inválido: {'; '.join(problems)}")
    return [
        {"inputs": {k: r["inputs"][k] for k in _INPUT_KEYS}, "expectations": r["expectations"]}
        for r in records
    ]


def make_predict_fn(detector: DuplicateDetectorPort) -> Callable[..., dict]:
    """`predict_fn` con argumentos con nombre: `mlflow.genai.evaluate` llama `predict_fn(**inputs)`.

    `@mlflow.trace` la vuelve el span raíz del caso: sin él, `evaluate` adjunta las assessments
    a la traza autologueada de Gemini, que no guarda los inputs ni la salida del detector.
    """

    @mlflow.trace(name="detect_open_duplicates")
    def predict_fn(incident_id: str, title: str, raw_text: str, duplicate_group_key: str) -> dict:
        return asdict(
            detector.detect_open_duplicates(incident_id, title, raw_text, duplicate_group_key)
        )

    return predict_fn


def build_scorers(skip_judge: bool) -> list:
    """Scorers deterministas y, salvo `--skip-judge`, el juez Gemini."""
    scorers: list = [duplicate_decision_exact, short_circuit_strategy]
    if not skip_judge:
        scorers.append(build_dedup_rationale_judge())
    return scorers


def run_evaluation(
    run_name: str,
    detector: DuplicateDetectorPort,
    params: dict[str, Any],
    data: list[dict],
    scorers: list,
) -> dict[str, float]:
    """Una corrida nombrada: registra parámetros, evalúa y devuelve las métricas agregadas."""
    with mlflow.start_run(run_name=run_name):
        mlflow.log_params(params)
        result = mlflow.genai.evaluate(
            data=data, predict_fn=make_predict_fn(detector), scorers=scorers
        )
    return dict(result.metrics)


def _print_comparison(metrics_by_run: dict[str, dict[str, float]]) -> None:
    names = sorted({name for metrics in metrics_by_run.values() for name in metrics})
    runs = list(metrics_by_run)
    width = max([len("métrica"), *map(len, names)])
    print(f"\nResumen comparativo ({EXPERIMENT_NAME}):")
    print(f"{'métrica':<{width}}  " + "  ".join(f"{run:>26}" for run in runs))
    for name in names:
        cells = []
        for run in runs:
            value = metrics_by_run[run].get(name)
            cells.append(f"{value:>26.3f}" if isinstance(value, (int, float)) else f"{'—':>26}")
        print(f"{name:<{width}}  " + "  ".join(cells))


def main(argv: Optional[list[str]] = None) -> int:
    """Punto de entrada: prepara `db-eval`, ejecuta ambas corridas e imprime la comparación."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--skip-judge",
        action="store_true",
        help="Solo scorers deterministas (sin el juez LLM dedup_rationale_groundedness).",
    )
    args = parser.parse_args(argv)

    missing = [name for name in ("GEMINI_API_KEY", "EVAL_DATABASE_URL") if not os.environ.get(name)]
    if missing:
        print(f"Faltan variables de entorno: {', '.join(missing)}", file=sys.stderr)
        return 1

    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", DEFAULT_TRACKING_URI))
    mlflow.set_experiment(EXPERIMENT_NAME)

    try:
        eval_dsn = resolve_eval_database_url()
        seeded = prepare_eval_environment()
        repository = create_repository(eval_dsn)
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

    data = load_dedup_dataset()
    scorers = build_scorers(args.skip_judge)
    base_params = {
        "dataset": DATASET_PATH.name,
        "n_cases": len(data),
        "corpus_size": len(seeded),
        "judge_model": "skipped"
        if args.skip_judge
        else os.environ.get("GEMINI_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL,
    }

    store = None
    try:
        heuristic = HeuristicDuplicateDetector(repository)
        metrics_by_run = {
            RUN_HEURISTIC: run_evaluation(
                RUN_HEURISTIC,
                heuristic,
                {**base_params, "detector": "HeuristicDuplicateDetector"},
                data,
                scorers,
            )
        }
        store = PgVectorIncidentSemanticStore(dsn=eval_dsn)
        agent = LangGraphDuplicateDetector(store, fallback=heuristic)
        metrics_by_run[RUN_AGENT] = run_evaluation(
            RUN_AGENT,
            agent,
            {
                **base_params,
                "detector": "LangGraphDuplicateDetector",
                "gemini_model": os.environ.get("GEMINI_MODEL") or _DEFAULT_LLM_MODEL,
                "min_similarity": _MIN_SIMILARITY,
                "expected_strategy_alias": f"{EXPECTED_AGENT}->{STRATEGY_LLM_VERIFIED}",
            },
            data,
            scorers,
        )
    finally:
        if store is not None:
            store.close()
        repository.conn.close()

    _print_comparison(metrics_by_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
