"""Inspector de corridas (`evals/inspect_eval.py`), 100% offline: sin servidor MLflow."""

import json
from types import SimpleNamespace

import pandas as pd
from mlflow.entities import AssessmentError, Expectation, Feedback

from evals.inspect_eval import (
    CaseReport,
    FeedbackRow,
    RunReport,
    latest_runs_by_name,
    render_experiment_markdown,
    trace_to_case,
)


def _case(incident_id, rationale="Mismo síntoma que INC-1001.", feedbacks=None):
    return CaseReport(
        incident_id=incident_id,
        inputs={"incident_id": incident_id, "title": f"Título {incident_id}"},
        outputs={
            "is_duplicate": True,
            "duplicate_of": ["INC-1001"],
            "strategy": "llm_verified",
            "rationale": rationale,
            "candidate_ids": ["INC-1001"],
        },
        expectations={"is_duplicate": True, "duplicate_of": ["INC-1001"]},
        feedbacks=feedbacks or [],
    )


def _runs():
    baseline = RunReport(
        run_name="dedup_heuristic_baseline",
        run_id="run-a",
        start_time="2026-12-01 10:00:00",
        metrics={"duplicate_decision_exact/mean": 0.5},
        cases=[_case("INC-1008"), _case("INC-1006")],
    )
    agent = RunReport(
        run_name="dedup_langgraph_agent",
        run_id="run-b",
        start_time="2026-12-01 10:05:00",
        metrics={
            "duplicate_decision_exact/mean": 0.875,
            "dedup_rationale_groundedness/mean": 1.0,
        },
        cases=[
            _case(
                "INC-1006",
                feedbacks=[
                    FeedbackRow("duplicate_decision_exact", "yes", "Coinciden a|b.\nOk."),
                    FeedbackRow("dedup_rationale_groundedness", "no", "Inventa una causa raíz."),
                ],
            )
        ],
    )
    return [baseline, agent]


def test_tabla_comparativa_con_ambas_corridas_y_guion_si_falta():
    md = render_experiment_markdown("incidentops-dedup-evals", _runs())
    assert "| métrica | dedup_heuristic_baseline | dedup_langgraph_agent |" in md
    assert "| duplicate_decision_exact/mean | 0.500 | 0.875 |" in md
    assert "| dedup_rationale_groundedness/mean | — | 1.000 |" in md


def test_casos_ordenados_por_incident_id():
    md = render_experiment_markdown("x", _runs())
    baseline = md.split("### dedup_heuristic_baseline")[1].split("### dedup_langgraph_agent")[0]
    assert baseline.index("#### INC-1006") < baseline.index("#### INC-1008")


def test_detalle_incluye_salida_rationale_expectativas_y_feedback():
    md = render_experiment_markdown("x", _runs())
    agent = md.split("### dedup_langgraph_agent")[1]
    assert '"strategy": "llm_verified"' in agent
    assert "> Mismo síntoma que INC-1001." in agent
    assert "**Expectativas:**" in agent
    assert "| dedup_rationale_groundedness | no | Inventa una causa raíz. |" in agent
    # `|` y saltos de línea escapados para no romper la tabla.
    assert "| duplicate_decision_exact | yes | Coinciden a\\|b.<br>Ok. |" in agent


def test_render_es_determinista():
    assert render_experiment_markdown("x", _runs()) == render_experiment_markdown("x", _runs())


def test_latest_runs_by_name_elige_la_mas_reciente_y_solo_metricas_mean():
    df = pd.DataFrame(
        [
            {
                "run_id": "old",
                "start_time": pd.Timestamp("2026-12-01 09:00"),
                "tags.mlflow.runName": "dedup_langgraph_agent",
                "metrics.duplicate_decision_exact/mean": 0.25,
                "metrics.other": 9.0,
            },
            {
                "run_id": "new",
                "start_time": pd.Timestamp("2026-12-02 09:00"),
                "tags.mlflow.runName": "dedup_langgraph_agent",
                "metrics.duplicate_decision_exact/mean": 0.75,
                "metrics.other": 9.0,
            },
            {
                "run_id": "base",
                "start_time": pd.Timestamp("2026-12-01 08:00"),
                "tags.mlflow.runName": "dedup_heuristic_baseline",
                "metrics.duplicate_decision_exact/mean": float("nan"),
                "metrics.other": 1.0,
            },
        ]
    )
    runs = latest_runs_by_name(df)
    assert [r.run_name for r in runs] == ["dedup_heuristic_baseline", "dedup_langgraph_agent"]
    assert runs[1].run_id == "new"
    assert runs[1].metrics == {"duplicate_decision_exact/mean": 0.75}
    assert runs[0].metrics == {}

    only = latest_runs_by_name(df, "dedup_heuristic_baseline")
    assert [r.run_id for r in only] == ["base"]
    assert latest_runs_by_name(df, "no-existe") == []


def test_trace_to_case_separa_expectativas_y_feedbacks():
    inputs = {"incident_id": "INC-1006", "title": "t", "raw_text": "r", "duplicate_group_key": "k"}
    outputs = {"is_duplicate": False, "duplicate_of": [], "rationale": "nada"}
    trace = SimpleNamespace(
        data=SimpleNamespace(request=json.dumps(inputs), response=json.dumps(outputs)),
        info=SimpleNamespace(
            assessments=[
                Feedback(name="short_circuit_strategy", value="no", rationale="degradó"),
                Expectation(name="is_duplicate", value=False),
                Feedback(
                    name="dedup_rationale_groundedness",
                    error=AssessmentError(error_code="TIMEOUT", error_message="sin respuesta"),
                ),
                Expectation(name="duplicate_of", value=[]),
            ]
        ),
    )
    case = trace_to_case(trace)
    assert case.incident_id == "INC-1006"
    assert case.inputs == inputs
    assert case.outputs == outputs
    assert case.expectations == {"is_duplicate": False, "duplicate_of": []}
    assert [f.name for f in case.feedbacks] == [
        "dedup_rationale_groundedness",
        "short_circuit_strategy",
    ]
    assert case.feedbacks[0].value == "ERROR: sin respuesta"
    assert case.feedbacks[1] == FeedbackRow("short_circuit_strategy", "no", "degradó")
