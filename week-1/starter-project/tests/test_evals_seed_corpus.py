"""Corpus canónico de evaluación (`evals/seed_corpus.py`), 100% offline.

Sin Docker ni Google AI: el repositorio es SQLite en memoria y la memoria semántica es un
doble que solo registra lo indexado. La guarda de `EVAL_DATABASE_URL` se prueba sin red.
"""

from typing import Optional

import pytest

from evals.seed_corpus import (
    CANONICAL_INCIDENT_IDS,
    CANONICAL_METADATA,
    RESERVED_DUPLICATE_QUERY_IDS,
    UnsafeEvalDatabaseError,
    reset_eval_tables,
    resolve_eval_database_url,
    seed_eval_corpus,
)
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.ports import IncidentSemanticSearchPort
from src.domain.models import IncidentStatus, SimilarIncidentMatch

EVAL_URL = "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval"
OPERATIONAL_URL = "postgresql://incidentops:incidentops@localhost:5432/incidentops"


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


def test_inc_1001_conserva_la_clave_canonica_de_semanas_2_y_3():
    assert CANONICAL_METADATA["INC-1001"].duplicate_group_key == "payments-gateway:outage"


def test_corpus_tiene_exactamente_los_8_incidentes_canonicos():
    assert CANONICAL_INCIDENT_IDS == (
        "INC-1001", "INC-1002", "INC-1003", "INC-1004",
        "INC-1005", "INC-1007", "INC-1009", "INC-1010",
    )
    assert not RESERVED_DUPLICATE_QUERY_IDS & set(CANONICAL_INCIDENT_IDS)


def test_siembra_excluye_las_consultas_de_duplicacion():
    repository = SQLiteIncidentRepository(":memory:")
    store = RecordingSemanticStore()
    assert isinstance(store, IncidentSemanticSearchPort)

    seeded = seed_eval_corpus(repository, store)

    assert seeded == list(CANONICAL_INCIDENT_IDS)
    assert set(store.indexed) == set(CANONICAL_INCIDENT_IDS)
    for reserved in ("INC-1006", "INC-1008"):
        assert reserved not in seeded
        assert reserved not in store.indexed
        assert repository.get_incident(reserved) is None


def test_siembra_asigna_metadatos_canonicos_y_estado_open():
    repository = SQLiteIncidentRepository(":memory:")
    seed_eval_corpus(repository)

    for incident_id, meta in CANONICAL_METADATA.items():
        incident = repository.get_incident(incident_id)
        assert incident is not None
        assert incident.status == "OPEN"
        assert incident.title == meta.title
        assert incident.component == meta.component
        assert incident.severity == meta.severity
        assert f"{incident.component}:{incident.symptom_category}" == meta.duplicate_group_key


def test_sembrar_dos_veces_es_idempotente():
    repository = SQLiteIncidentRepository(":memory:")
    seed_eval_corpus(repository)
    seed_eval_corpus(repository)
    assert len(repository.list_active_incidents()) == len(CANONICAL_INCIDENT_IDS)


def test_acepta_la_base_aislada_de_evaluacion():
    environ = {"EVAL_DATABASE_URL": EVAL_URL, "DATABASE_URL": OPERATIONAL_URL}
    assert resolve_eval_database_url(environ) == EVAL_URL


@pytest.mark.parametrize("database_url", [None, OPERATIONAL_URL])
@pytest.mark.parametrize(
    "eval_url",
    [
        OPERATIONAL_URL,
        "postgresql://incidentops:incidentops@localhost:5433/incidentops",
    ],
)
def test_bloquea_la_base_operativa_incidentops(eval_url, database_url):
    environ = {"EVAL_DATABASE_URL": eval_url}
    if database_url:
        environ["DATABASE_URL"] = database_url
    with pytest.raises(UnsafeEvalDatabaseError):
        resolve_eval_database_url(environ)


@pytest.mark.parametrize(
    "environ",
    [
        {},
        {"EVAL_DATABASE_URL": "  "},
        {"EVAL_DATABASE_URL": "sqlite:///incidentops_eval"},
        {"EVAL_DATABASE_URL": "postgresql://u:p@localhost:5433/otra_base"},
        # Misma URL que la operativa, aunque termine en `_eval`.
        {
            "EVAL_DATABASE_URL": "postgresql://u:p@localhost:5432/incidentops_eval",
            "DATABASE_URL": "postgresql://u:p@localhost:5432/incidentops_eval",
        },
        # Misma base con otras credenciales y puerto implícito.
        {
            "EVAL_DATABASE_URL": "postgresql://otro:clave@localhost/incidentops_eval",
            "DATABASE_URL": "postgresql://u:p@LOCALHOST:5432/incidentops_eval",
        },
    ],
)
def test_rechaza_urls_de_evaluacion_inseguras(environ):
    with pytest.raises(UnsafeEvalDatabaseError):
        resolve_eval_database_url(environ)


def test_reset_rechaza_la_base_operativa_sin_conectarse():
    with pytest.raises(UnsafeEvalDatabaseError):
        reset_eval_tables(OPERATIONAL_URL)
