"""Scorers y runner de evaluación de duplicados (`evals/`), 100% offline.

Sin MLflow server, Docker ni Google AI: los scorers se llaman directamente, el juez solo se
construye (no se invoca) y el baseline heurístico corre sobre SQLite en memoria.
"""

import pytest

from evals.run_dedup_eval import load_dedup_dataset, make_predict_fn
from evals.scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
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
