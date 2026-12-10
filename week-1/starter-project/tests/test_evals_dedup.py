"""Scorers y runner de evaluación de duplicados (`evals/`), 100% offline.

Sin MLflow server, Docker ni Google AI: los scorers se llaman directamente, el juez solo se
construye (no se invoca) y el baseline heurístico corre sobre SQLite en memoria.
"""

import inspect
import json
import re

import mlflow
import pytest

from evals.run_dedup_eval import load_dedup_dataset, make_predict_fn
from evals.scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.scorers.dedup_scorers import _JUDGE_INSTRUCTIONS
from evals.seed_corpus import CANONICAL_INCIDENT_IDS, seed_eval_corpus
from src.adapters.outbound.langgraph_duplicate_detector import HeuristicDuplicateDetector
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository


def _outputs(is_duplicate, duplicate_of, strategy="llm_verified"):
    return {
        "is_duplicate": is_duplicate,
        "duplicate_of": duplicate_of,
        "strategy": strategy,
        "rationale": "r",
        "candidate_ids": duplicate_of,
    }


def _expect(is_duplicate, duplicate_of, strategy="llm_verified"):
    return {
        "is_duplicate": is_duplicate,
        "duplicate_of": duplicate_of,
        "expected_agent_strategy": strategy,
    }


def test_decision_exacta_acierta_sin_importar_el_orden():
    feedback = duplicate_decision_exact(
        outputs=_outputs(True, ["INC-1009", "INC-1003"]),
        expectations=_expect(True, ["INC-1003", "INC-1009"]),
    )
    assert feedback.value == "yes"


def test_decision_exacta_falla_con_falso_positivo_y_lo_nombra():
    feedback = duplicate_decision_exact(
        outputs=_outputs(True, ["INC-1003", "INC-1009"]),
        expectations=_expect(True, ["INC-1003"]),
    )
    assert feedback.value == "no"
    assert "sobran INC-1009" in feedback.rationale


def test_decision_exacta_falla_con_decision_invertida():
    feedback = duplicate_decision_exact(
        outputs=_outputs(False, []), expectations=_expect(True, ["INC-1001"])
    )
    assert feedback.value == "no"
    assert "is_duplicate=False" in feedback.rationale
    assert "faltan INC-1001" in feedback.rationale


@pytest.mark.parametrize(
    ("strategy", "expected_strategy", "value"),
    [
        ("heuristic_fallback", "llm_verified", "no"),
        ("heuristic_fallback", "semantic_short_circuit", "no"),
        ("llm_verified", "llm_verified", "yes"),
        ("semantic_short_circuit", "llm_verified", "no"),
        ("semantic_short_circuit", "semantic_short_circuit", "yes"),
        ("llm_verified", "semantic_short_circuit", "no"),
        ("group_key_heuristic", "llm_verified", "no"),
        ("llm_verified", "langgraph_semantic_agent", "yes"),
        ("heuristic_fallback", "langgraph_semantic_agent", "no"),
        ("group_key_heuristic", "langgraph_semantic_agent", "no"),
        ("semantic_short_circuit", "langgraph_semantic_agent", "no"),
    ],
)
def test_estrategia_del_agente(strategy, expected_strategy, value):
    feedback = short_circuit_strategy(
        outputs=_outputs(False, [], strategy), expectations=_expect(False, [], expected_strategy)
    )
    assert feedback.value == value


def test_juez_usa_gemini_judge_model(monkeypatch):
    monkeypatch.setenv("GEMINI_JUDGE_MODEL", "gemini-x-test")
    judge = build_dedup_rationale_judge()
    assert judge.name == "dedup_rationale_groundedness"
    assert judge.model == "gemini:/gemini-x-test"
    assert judge.aggregations == ["mean"]


def test_juez_por_defecto_es_gemini_2_5_flash(monkeypatch):
    monkeypatch.delenv("GEMINI_JUDGE_MODEL", raising=False)
    assert build_dedup_rationale_judge().model == "gemini:/gemini-2.5-flash"


def test_juez_solo_usa_variables_reservadas():
    assert set(re.findall(r"{{\s*(\w+)\s*}}", _JUDGE_INSTRUCTIONS)) == {
        "inputs",
        "outputs",
        "expectations",
    }
    # Ninguna variable con acceso a campos (`{{ outputs.rationale }}`) ni otra plantilla.
    assert len(re.findall(r"{{", _JUDGE_INSTRUCTIONS)) == 3


def test_inputs_tienen_exactamente_las_4_llaves_de_predict_fn():
    params = set(inspect.signature(make_predict_fn(object())).parameters)
    assert params == {"incident_id", "title", "raw_text", "duplicate_group_key"}
    for case in load_dedup_dataset():
        assert set(case["inputs"]) == params


def test_predict_fn_es_el_span_raiz_con_inputs_y_salida(tmp_path, monkeypatch):
    # Store de tracking aislado en tmp_path: nunca el servidor ni un mlflow.db del repo.
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    mlflow.set_tracking_uri(None)
    repository = SQLiteIncidentRepository(":memory:")
    seed_eval_corpus(repository)
    predict_fn = make_predict_fn(HeuristicDuplicateDetector(repository))
    case = next(c for c in load_dedup_dataset() if c["inputs"]["incident_id"] == "INC-1006")
    result = predict_fn(**case["inputs"])
    mlflow.flush_trace_async_logging()
    trace = mlflow.get_trace(mlflow.get_last_active_trace_id())
    span = trace.data.spans[0]
    assert span.name == "detect_open_duplicates" and span.parent_id is None
    assert span.inputs == case["inputs"]
    assert span.outputs == result


def test_load_dedup_dataset_rechaza_llaves_extra(tmp_path):
    case = load_dedup_dataset()[0]
    path = tmp_path / "golden.json"
    path.write_text(
        json.dumps([{**case, "inputs": {**case["inputs"], "case_id": "X"}}]), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="sobran en inputs case_id"):
        load_dedup_dataset(path)


def test_golden_set_es_coherente_con_el_corpus_canonico():
    data = load_dedup_dataset()
    assert len(data) == 8
    query_ids = {case["inputs"]["incident_id"] for case in data}
    assert {"INC-1006", "INC-1008"} <= query_ids
    assert not query_ids & set(CANONICAL_INCIDENT_IDS)
    for case in data:
        expected = case["expectations"]
        assert set(expected["duplicate_of"]) <= set(CANONICAL_INCIDENT_IDS)
        assert expected["is_duplicate"] == bool(expected["duplicate_of"])


def test_baseline_heuristico_offline_sobre_el_corpus():
    repository = SQLiteIncidentRepository(":memory:")
    seed_eval_corpus(repository)
    predict_fn = make_predict_fn(HeuristicDuplicateDetector(repository))
    by_id = {case["inputs"]["incident_id"]: case for case in load_dedup_dataset()}

    inc_1006 = predict_fn(**by_id["INC-1006"]["inputs"])
    assert inc_1006["duplicate_of"] == ["INC-1001"]
    assert inc_1006["strategy"] == "group_key_heuristic"

    # Falso positivo documentado: INC-1009 comparte la clave reporting-api:latency.
    inc_1008 = predict_fn(**by_id["INC-1008"]["inputs"])
    assert inc_1008["duplicate_of"] == ["INC-1003", "INC-1009"]
    feedback = duplicate_decision_exact(
        outputs=inc_1008, expectations=by_id["INC-1008"]["expectations"]
    )
    assert feedback.value == "no"
