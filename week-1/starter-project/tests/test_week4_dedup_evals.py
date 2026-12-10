"""Evaluaciones de duplicados de Semana 4 (`evals/`), 100% offline.

Sin Gemini, Docker ni servidor MLflow: el repositorio y la memoria semántica son dobles en
memoria, la guarda de `EVAL_DATABASE_URL` se prueba con diccionarios, el juez solo se
construye (con los sockets bloqueados) y el reporte se renderiza con corridas armadas a mano.
"""

import json
import socket
from collections import Counter
from typing import Optional

import pytest
from mlflow.entities import Feedback

from evals.inspect_eval import CaseReport, FeedbackRow, RunReport, render_experiment_markdown
from evals.run_dedup_eval import DATASET_PATH, load_dedup_dataset
from evals.scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.seed_corpus import (
    CANONICAL_INCIDENT_IDS,
    CANONICAL_METADATA,
    DEFAULT_SAMPLE_PATH,
    RESERVED_DUPLICATE_QUERY_IDS,
    SeedRecord,
    load_seed_corpus,
    resolve_eval_database_url,
    seed_eval_corpus,
)
from src.application.ports import IncidentRepositoryPort, IncidentSemanticSearchPort
from src.domain.models import Incident, IncidentStatus, SimilarIncidentMatch

EVAL_URL = "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval"
EVAL_URL_COMPOSE = "postgresql://incidentops:incidentops@db-eval:5432/incidentops_eval"
OPERATIONAL_URL = "postgresql://incidentops:incidentops@localhost:5432/incidentops"

GOLDEN_CATEGORIES = (
    "duplicado_lexico",
    "duplicado_parafraseado",
    "trampa_falso_positivo",
    "incidente_unico",
)


class InMemoryIncidentRepository:
    """Doble de `IncidentRepositoryPort` respaldado por un diccionario."""

    def __init__(self) -> None:
        self.incidents: dict[str, Incident] = {}

    def save_incident(self, incident: Incident) -> None:
        self.incidents[incident.incident_id] = incident

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        return self.incidents.get(incident_id)

    def find_open_duplicates(self, component: str, symptom_category: str) -> list[Incident]:
        return [
            i
            for i in self.incidents.values()
            if i.component == component
            and i.symptom_category == symptom_category
            and i.status != "RESOLVED"
        ]

    def list_active_incidents(self, component_filter: Optional[str] = None) -> list[Incident]:
        return [
            i
            for i in self.incidents.values()
            if i.status != "RESOLVED" and component_filter in (None, i.component)
        ]

    def check_health(self) -> bool:
        return True


class RecordingSemanticStore:
    """Doble de `IncidentSemanticSearchPort` que registra los incidentes indexados."""

    def __init__(self) -> None:
        self.indexed: dict[str, dict] = {}

    def index_incident(
        self, incident_id: str, title: str, raw_text: str, component: str, status: IncidentStatus
    ) -> None:
        self.indexed[incident_id] = {
            "title": title, "raw_text": raw_text, "component": component, "status": status,
        }

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        return []


@pytest.fixture
def no_network(monkeypatch):
    """Cualquier intento de abrir una conexión de red hace fallar la prueba."""

    def _blocked(*args, **kwargs):
        raise AssertionError("La prueba intentó una llamada de red.")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


# --- load_seed_corpus ---------------------------------------------------------------------


def test_load_seed_corpus_carga_exactamente_8_incidentes_sin_las_consultas():
    records = load_seed_corpus()

    assert len(records) == 8
    assert all(isinstance(r, SeedRecord) for r in records)
    ids = [r.incident.incident_id for r in records]
    assert ids == list(CANONICAL_INCIDENT_IDS)
    assert "INC-1006" not in ids and "INC-1008" not in ids
    assert RESERVED_DUPLICATE_QUERY_IDS == {"INC-1006", "INC-1008"}


def test_load_seed_corpus_toma_el_texto_crudo_del_fixture_de_semana_1():
    with open(DEFAULT_SAMPLE_PATH, encoding="utf-8") as fixture:
        raw_by_id = {item["id"]: item for item in json.load(fixture)}
    assert {"INC-1006", "INC-1008"} <= set(raw_by_id)

    for record in load_seed_corpus():
        incident = record.incident
        meta = CANONICAL_METADATA[incident.incident_id]
        assert record.raw_text == raw_by_id[incident.incident_id]["raw_text"]
        assert incident.status == "OPEN"
        assert incident.title == meta.title
        assert record.duplicate_group_key == meta.duplicate_group_key


def test_load_seed_corpus_falla_si_falta_un_incidente_canonico(tmp_path):
    with open(DEFAULT_SAMPLE_PATH, encoding="utf-8") as fixture:
        items = [i for i in json.load(fixture) if i["id"] != "INC-1001"]
    path = tmp_path / "sample.json"
    path.write_text(json.dumps(items), encoding="utf-8")

    with pytest.raises(ValueError, match="INC-1001"):
        load_seed_corpus(path)


# --- seed_eval_corpus con dobles en memoria ------------------------------------------------


def test_seed_eval_corpus_con_repositorio_y_store_falsos():
    repository = InMemoryIncidentRepository()
    store = RecordingSemanticStore()
    assert isinstance(repository, IncidentRepositoryPort)
    assert isinstance(store, IncidentSemanticSearchPort)

    seeded = seed_eval_corpus(repository, store)

    assert seeded == list(CANONICAL_INCIDENT_IDS)
    assert set(repository.incidents) == set(CANONICAL_INCIDENT_IDS)
    assert set(store.indexed) == set(CANONICAL_INCIDENT_IDS)
    for incident_id, meta in CANONICAL_METADATA.items():
        assert repository.get_incident(incident_id).component == meta.component
        assert store.indexed[incident_id]["title"] == meta.title
        assert store.indexed[incident_id]["status"] == "OPEN"
    for reserved in RESERVED_DUPLICATE_QUERY_IDS:
        assert repository.get_incident(reserved) is None
        assert reserved not in store.indexed


def test_seed_eval_corpus_sin_memoria_semantica_y_dos_veces():
    repository = InMemoryIncidentRepository()
    seed_eval_corpus(repository)
    seed_eval_corpus(repository)
    assert len(repository.list_active_incidents()) == 8


# --- resolve_eval_database_url -------------------------------------------------------------


@pytest.mark.parametrize("eval_url", [EVAL_URL, EVAL_URL_COMPOSE])
@pytest.mark.parametrize("database_url", [None, OPERATIONAL_URL])
def test_acepta_la_base_aislada_db_eval(eval_url, database_url):
    environ = {"EVAL_DATABASE_URL": eval_url}
    if database_url:
        environ["DATABASE_URL"] = database_url
    assert resolve_eval_database_url(environ) == eval_url


@pytest.mark.parametrize(
    "environ",
    [
        {"EVAL_DATABASE_URL": OPERATIONAL_URL},
        {"EVAL_DATABASE_URL": OPERATIONAL_URL, "DATABASE_URL": OPERATIONAL_URL},
        {"EVAL_DATABASE_URL": "postgresql://incidentops:incidentops@localhost:5433/incidentops"},
        {"EVAL_DATABASE_URL": "postgresql://incidentops:incidentops@db:5432/incidentops"},
        {},
        {"EVAL_DATABASE_URL": ""},
        {"EVAL_DATABASE_URL": "   "},
    ],
    ids=[
        "operativa",
        "operativa-igual-a-database-url",
        "incidentops-en-5433",
        "servicio-db",
        "ausente",
        "vacia",
        "solo-espacios",
    ],
)
def test_rechaza_base_operativa_o_url_vacia_con_value_error(environ):
    with pytest.raises(ValueError):
        resolve_eval_database_url(environ)


# --- golden set ----------------------------------------------------------------------------


def test_golden_set_tiene_8_casos_validos_y_balanceados():
    with open(DATASET_PATH, encoding="utf-8") as fixture:
        raw = json.load(fixture)

    assert len(raw) == 8
    assert len({case["case_id"] for case in raw}) == 8
    assert Counter(case["category"] for case in raw) == {c: 2 for c in GOLDEN_CATEGORIES}

    # `load_dedup_dataset` valida llaves de inputs/expectations y no lanza.
    dataset = load_dedup_dataset()
    assert len(dataset) == 8
    query_ids = {case["inputs"]["incident_id"] for case in dataset}
    assert len(query_ids) == 8
    assert not query_ids & set(CANONICAL_INCIDENT_IDS)
    for case in dataset:
        assert set(case["inputs"]) == {"incident_id", "title", "raw_text", "duplicate_group_key"}
        expected = case["expectations"]
        assert expected["is_duplicate"] == bool(expected["duplicate_of"])
        assert set(expected["duplicate_of"]) <= set(CANONICAL_INCIDENT_IDS)


def test_golden_set_duplicados_y_no_duplicados_por_categoria():
    with open(DATASET_PATH, encoding="utf-8") as fixture:
        raw = json.load(fixture)
    for case in raw:
        is_duplicate = case["expectations"]["is_duplicate"]
        if case["category"].startswith("duplicado_"):
            assert is_duplicate, case["case_id"]
        else:
            assert not is_duplicate, case["case_id"]


# --- scorers deterministas -----------------------------------------------------------------


def _outputs(is_duplicate, duplicate_of, strategy="llm_verified"):
    return {
        "is_duplicate": is_duplicate,
        "duplicate_of": duplicate_of,
        "strategy": strategy,
        "rationale": "r",
        "candidate_ids": duplicate_of,
    }


def _expect(is_duplicate, duplicate_of, strategy="langgraph_semantic_agent"):
    return {
        "is_duplicate": is_duplicate,
        "duplicate_of": duplicate_of,
        "expected_agent_strategy": strategy,
    }


@pytest.mark.parametrize(
    ("outputs", "expectations", "value"),
    [
        (_outputs(True, ["INC-1001"]), _expect(True, ["INC-1001"]), "yes"),
        (_outputs(False, []), _expect(False, []), "yes"),
        (_outputs(True, ["INC-1003", "INC-1009"]), _expect(True, ["INC-1003"]), "no"),
        (_outputs(False, []), _expect(True, ["INC-1001"]), "no"),
        (_outputs(True, ["INC-1005"]), _expect(False, []), "no"),
    ],
    ids=["duplicado-exacto", "unico-exacto", "falso-positivo", "omitido", "decision-invertida"],
)
def test_duplicate_decision_exact_devuelve_feedback_yes_no(outputs, expectations, value):
    feedback = duplicate_decision_exact(outputs=outputs, expectations=expectations)
    assert isinstance(feedback, Feedback)
    assert feedback.value == value
    assert feedback.rationale


def test_duplicate_decision_exact_es_yes_si_la_salida_replica_el_golden_set():
    for case in load_dedup_dataset():
        expected = case["expectations"]
        feedback = duplicate_decision_exact(
            outputs=_outputs(expected["is_duplicate"], list(expected["duplicate_of"])),
            expectations=expected,
        )
        assert feedback.value == "yes", case["inputs"]["incident_id"]


@pytest.mark.parametrize(
    ("strategy", "expected_strategy", "value"),
    [
        ("llm_verified", "langgraph_semantic_agent", "yes"),
        ("semantic_short_circuit", "semantic_short_circuit", "yes"),
        ("heuristic_fallback", "langgraph_semantic_agent", "no"),
        ("heuristic_fallback", "semantic_short_circuit", "no"),
        ("llm_verified", "semantic_short_circuit", "no"),
        ("semantic_short_circuit", "langgraph_semantic_agent", "no"),
        ("group_key_heuristic", "langgraph_semantic_agent", "no"),
    ],
)
def test_short_circuit_strategy_devuelve_feedback_yes_no(strategy, expected_strategy, value):
    feedback = short_circuit_strategy(
        outputs=_outputs(False, [], strategy), expectations=_expect(False, [], expected_strategy)
    )
    assert isinstance(feedback, Feedback)
    assert feedback.value == value
    assert feedback.rationale


# --- juez LLM ------------------------------------------------------------------------------


def test_juez_se_construye_con_uri_gemini_sin_red(no_network, monkeypatch):
    monkeypatch.delenv("GEMINI_JUDGE_MODEL", raising=False)
    judge = build_dedup_rationale_judge(judge_model="gemini-2.5-flash")
    assert judge.name == "dedup_rationale_groundedness"
    assert judge.model == "gemini:/gemini-2.5-flash"
    assert judge.aggregations == ["mean"]


def test_juez_argumento_explicito_gana_a_la_variable_de_entorno(no_network, monkeypatch):
    monkeypatch.setenv("GEMINI_JUDGE_MODEL", "gemini-otro-modelo")
    judge = build_dedup_rationale_judge(judge_model="gemini-2.5-flash")
    assert judge.model == "gemini:/gemini-2.5-flash"


# --- render_experiment_markdown ------------------------------------------------------------


def _case(incident_id, feedbacks=None):
    return CaseReport(
        incident_id=incident_id,
        inputs={"incident_id": incident_id, "title": f"Título {incident_id}"},
        outputs={
            "is_duplicate": True,
            "duplicate_of": ["INC-1001"],
            "strategy": "llm_verified",
            "rationale": "Mismo 502 en cobros con tarjeta que INC-1001.",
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
        cases=[_case("INC-3101"), _case("INC-1006")],
    )
    agent = RunReport(
        run_name="dedup_langgraph_agent",
        run_id="run-b",
        start_time="2026-12-01 10:05:00",
        metrics={
            "duplicate_decision_exact/mean": 0.875,
            "short_circuit_strategy/mean": 0.75,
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
    empty = RunReport(
        run_name="dedup_vacia", run_id="run-c", start_time="2026-12-01 10:10:00", metrics={}
    )
    return [baseline, agent, empty]


def test_render_tabla_comparativa_de_corridas():
    md = render_experiment_markdown("incidentops-dedup-evals", _runs())
    assert md.startswith("# Reporte de evaluación: `incidentops-dedup-evals`\n")
    assert "- **dedup_heuristic_baseline**: `run-a` (2026-12-01 10:00:00)" in md
    assert "| métrica | dedup_heuristic_baseline | dedup_langgraph_agent | dedup_vacia |" in md
    assert "|---|---:|---:|---:|" in md
    assert "| duplicate_decision_exact/mean | 0.500 | 0.875 | — |" in md
    assert "| short_circuit_strategy/mean | — | 0.750 | — |" in md
    # Métricas en orden alfabético.
    assert md.index("| duplicate_decision_exact/mean") < md.index("| short_circuit_strategy/mean")


def test_render_detalle_caso_por_caso_con_feedback():
    md = render_experiment_markdown("x", _runs())
    baseline = md.split("### dedup_heuristic_baseline")[1].split("### dedup_langgraph_agent")[0]
    assert baseline.index("#### INC-1006") < baseline.index("#### INC-3101")
    assert "_(sin feedback)_" in baseline

    agent = md.split("### dedup_langgraph_agent")[1].split("### dedup_vacia")[0]
    assert "**Título:** Título INC-1006" in agent
    assert '"strategy": "llm_verified"' in agent
    assert '"rationale"' not in agent.split("**Rationale del sistema:**")[0]
    assert "> Mismo 502 en cobros con tarjeta que INC-1001." in agent
    assert "**Expectativas:**" in agent
    assert "| name | value | rationale |" in agent
    assert "| duplicate_decision_exact | yes | Coinciden a\\|b.<br>Ok. |" in agent
    assert "| dedup_rationale_groundedness | no | Inventa una causa raíz. |" in agent

    assert "_(sin trazas)_" in md.split("### dedup_vacia")[1]


def test_render_sin_metricas_y_determinista():
    empty = RunReport(run_name="solo", run_id="r", start_time="t", metrics={})
    assert "_(sin métricas */mean)_" in render_experiment_markdown("x", [empty])
    assert render_experiment_markdown("x", _runs()) == render_experiment_markdown("x", _runs())
    assert render_experiment_markdown("x", _runs()).endswith("\n")
