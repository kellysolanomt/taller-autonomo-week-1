"""Inspecciona en MLflow 3 las corridas de evaluación de duplicados, caso por caso.

Toma la corrida más reciente de cada `run_name` del experimento (por defecto
`incidentops-dedup-evals`), imprime la tabla comparativa de métricas `*/mean` y luego el
detalle de cada caso ordenado por `incident_id`: salida estructurada, rationale del sistema,
expectativas y cada Feedback (name, value, rationale) de los scorers y el juez.

Ejecutar: `uv run --env-file .env python -m evals.inspect_eval [--run-name X] [--output reporte.md]`.
"""

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import mlflow
from mlflow.entities import Expectation, Feedback

from evals.run_dedup_eval import DEFAULT_TRACKING_URI, EXPERIMENT_NAME

_RUN_NAME_COLUMN = "tags.mlflow.runName"
_METRIC_PREFIX = "metrics."
_METRIC_SUFFIX = "/mean"
_STRUCTURED_KEYS = (
    # Duplicados (Semana 4).
    "is_duplicate",
    "duplicate_of",
    "candidate_ids",
    # Triaje (spec 006).
    "severity",
    "recommended_team",
    "similar_incident_ids",
    # Ambos.
    "strategy",
)


@dataclass
class FeedbackRow:
    name: str
    value: Any
    rationale: Optional[str] = None


@dataclass
class CaseReport:
    incident_id: str
    inputs: dict
    outputs: Optional[dict]
    expectations: dict = field(default_factory=dict)
    feedbacks: list[FeedbackRow] = field(default_factory=list)


@dataclass
class RunReport:
    run_name: str
    run_id: str
    start_time: str
    metrics: dict[str, float]
    cases: list[CaseReport] = field(default_factory=list)


def latest_runs_by_name(runs_df, run_name: Optional[str] = None) -> list[RunReport]:
    """Corrida más reciente de cada `run_name` (sin casos), con solo métricas `*/mean`."""
    if runs_df is None or len(runs_df) == 0 or _RUN_NAME_COLUMN not in runs_df.columns:
        return []
    df = runs_df.sort_values("start_time", ascending=False)
    if run_name is not None:
        df = df[df[_RUN_NAME_COLUMN] == run_name]
    metric_columns = [
        c for c in df.columns if c.startswith(_METRIC_PREFIX) and c.endswith(_METRIC_SUFFIX)
    ]
    reports = []
    for name, group in df.groupby(_RUN_NAME_COLUMN, sort=True):
        row = group.iloc[0]
        metrics = {
            column[len(_METRIC_PREFIX) :]: float(row[column])
            for column in metric_columns
            if row[column] == row[column]  # descarta NaN
        }
        reports.append(
            RunReport(
                run_name=str(name),
                run_id=str(row["run_id"]),
                start_time=str(row["start_time"]),
                metrics=metrics,
            )
        )
    return reports


def _load_json(raw: Optional[str]) -> Any:
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


def trace_to_case(trace) -> CaseReport:
    """Convierte una traza de `mlflow.genai.evaluate` en un `CaseReport`."""
    inputs = _load_json(trace.data.request) or {}
    if isinstance(inputs, dict) and set(inputs) == {"inputs"} and isinstance(inputs["inputs"], dict):
        inputs = inputs["inputs"]
    outputs = _load_json(trace.data.response)

    expectations: dict = {}
    feedbacks: list[FeedbackRow] = []
    for assessment in sorted(trace.info.assessments, key=lambda a: a.name):
        if isinstance(assessment, Expectation):
            expectations[assessment.name] = assessment.value
        elif isinstance(assessment, Feedback):
            value = assessment.value
            if assessment.error is not None:
                message = getattr(assessment.error, "error_message", None) or str(assessment.error)
                value = f"ERROR: {message}"
            feedbacks.append(FeedbackRow(assessment.name, value, assessment.rationale))

    incident_id = inputs.get("incident_id", "?") if isinstance(inputs, dict) else "?"
    return CaseReport(str(incident_id), inputs, outputs, expectations, feedbacks)


def collect_run_report(experiment_id: str, run: RunReport) -> RunReport:
    """Completa `run.cases` con las trazas evaluadas de la corrida, ordenadas por `incident_id`.

    Se descartan las trazas sin assessments (p. ej. llamadas autologueadas de embeddings).
    """
    traces = mlflow.search_traces(locations=[experiment_id], run_id=run.run_id, return_type="list")
    cases = (trace_to_case(t) for t in traces if t.info.assessments)
    run.cases = sorted(cases, key=lambda c: c.incident_id)
    return run


def _cell(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text.replace("|", "\\|").replace("\r", "").replace("\n", "<br>")


def _json_block(value: Any) -> list[str]:
    return ["```json", json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True), "```"]


def _render_case(case: CaseReport) -> list[str]:
    lines = [f"#### {case.incident_id}", ""]
    if isinstance(case.inputs, dict) and case.inputs.get("title"):
        lines += [f"**Título:** {case.inputs['title']}", ""]

    lines += ["**Salida estructurada:**", ""]
    if isinstance(case.outputs, dict):
        structured = {k: case.outputs[k] for k in _STRUCTURED_KEYS if k in case.outputs}
        lines += _json_block(structured)
        rationale = case.outputs.get("rationale")
    else:
        lines += _json_block(case.outputs)
        rationale = None
    lines += ["", "**Rationale del sistema:**", ""]
    if rationale:
        lines += ["> " + line for line in str(rationale).splitlines()]
    else:
        lines.append("_(sin rationale)_")

    lines += ["", "**Expectativas:**", ""]
    lines += _json_block(case.expectations)

    lines += ["", "**Feedback:**", ""]
    if case.feedbacks:
        lines += ["| name | value | rationale |", "|---|---|---|"]
        for fb in case.feedbacks:
            lines.append(f"| {_cell(fb.name)} | {_cell(fb.value)} | {_cell(fb.rationale or '')} |")
    else:
        lines.append("_(sin feedback)_")
    lines.append("")
    return lines


def render_experiment_markdown(experiment_name: str, runs: list[RunReport]) -> str:
    """Reporte Markdown determinista: tabla comparativa `*/mean` y detalle caso por caso."""
    lines = [f"# Reporte de evaluación: `{experiment_name}`", "", "## Corridas", ""]
    for run in runs:
        lines.append(f"- **{run.run_name}**: `{run.run_id}` ({run.start_time})")

    lines += ["", "## Métricas comparativas", ""]
    names = sorted({name for run in runs for name in run.metrics})
    if names:
        lines.append("| métrica | " + " | ".join(run.run_name for run in runs) + " |")
        lines.append("|---|" + "---:|" * len(runs))
        for name in names:
            cells = []
            for run in runs:
                value = run.metrics.get(name)
                cells.append(f"{value:.3f}" if isinstance(value, (int, float)) else "—")
            lines.append(f"| {name} | " + " | ".join(cells) + " |")
    else:
        lines.append("_(sin métricas */mean)_")

    lines += ["", "## Detalle por caso", ""]
    for run in runs:
        lines += [f"### {run.run_name}", ""]
        if not run.cases:
            lines += ["_(sin trazas)_", ""]
        for case in sorted(run.cases, key=lambda c: c.incident_id):
            lines += _render_case(case)
    return "\n".join(lines).rstrip() + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    """Punto de entrada: consulta MLflow, imprime el reporte y opcionalmente lo exporta."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--experiment", default=EXPERIMENT_NAME, help="Nombre del experimento.")
    parser.add_argument("--run-name", default=None, help="Filtra una sola corrida por run_name.")
    parser.add_argument(
        "--tracking-uri",
        default=os.environ.get("MLFLOW_TRACKING_URI", DEFAULT_TRACKING_URI),
        help="URI del servidor de tracking (por defecto MLFLOW_TRACKING_URI).",
    )
    parser.add_argument("--output", type=Path, default=None, help="Ruta del reporte Markdown.")
    args = parser.parse_args(argv)

    mlflow.set_tracking_uri(args.tracking_uri)
    experiment = mlflow.get_experiment_by_name(args.experiment)
    if experiment is None:
        print(f"No existe el experimento {args.experiment!r} en {args.tracking_uri}.", file=sys.stderr)
        return 1

    runs_df = mlflow.search_runs(
        experiment_ids=[experiment.experiment_id], order_by=["start_time DESC"]
    )
    runs = latest_runs_by_name(runs_df, args.run_name)
    if not runs:
        detail = f" con run_name={args.run_name!r}" if args.run_name else ""
        print(f"No hay corridas{detail} en {args.experiment!r}.", file=sys.stderr)
        return 1

    for run in runs:
        collect_run_report(experiment.experiment_id, run)
    report = render_experiment_markdown(args.experiment, runs)
    # Los rationales traen símbolos como "∅" que la consola cp1252 de Windows no codifica.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(report)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
        print(f"Reporte exportado a {args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
