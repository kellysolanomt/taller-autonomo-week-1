"""Semana 3: agente de deduplicación (LangGraph) y herramientas MCP, 100% offline.

Sin red, sin Docker ni Google AI: el almacén semántico es un doble en memoria con
similitud coseno sobre bolsa de palabras y el LLM es un doble determinista.
"""

import math
import re
import subprocess
import sys
import unicodedata
from datetime import datetime
from typing import Optional

import pytest

from src.adapters.inbound.mcp_server import build_server
from src.adapters.outbound.factory import create_incident_service
from src.adapters.outbound.langgraph_duplicate_detector import (
    HeuristicDuplicateDetector,
    LangGraphDuplicateDetector,
    _VerificationOutput,
    _VerifiedDuplicate,
)
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.ports import IncidentSemanticSearchPort
from src.domain.models import Incident, IncidentStatus, SimilarIncidentMatch

_STOPWORDS = {"el", "la", "los", "las", "de", "del", "a", "en", "por", "para", "y", "un", "una"}


def _tokens(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return [t for t in re.findall(r"[a-z0-9]+", plain) if t not in _STOPWORDS]


def _cosine(a: str, b: str) -> float:
    va, vb = {}, {}
    for t in _tokens(a):
        va[t] = va.get(t, 0) + 1
    for t in _tokens(b):
        vb[t] = vb.get(t, 0) + 1
    dot = sum(va[t] * vb.get(t, 0) for t in va)
    norm = math.sqrt(sum(v * v for v in va.values())) * math.sqrt(sum(v * v for v in vb.values()))
    return dot / norm if norm else 0.0


class InMemorySemanticStore:
    """Doble en memoria de `IncidentSemanticSearchPort` (coseno sobre bolsa de palabras)."""

    def __init__(self) -> None:
        self._rows: dict[str, dict] = {}

    def index_incident(self, incident_id: str, title: str, raw_text: str, component: str,
                       status: IncidentStatus) -> None:
        self._rows[incident_id] = {"title": title, "raw_text": raw_text,
                                   "component": component, "status": status}

    def search_similar(self, query_text: str, limit: int = 5, only_open: bool = True,
                       exclude_incident_id: Optional[str] = None,
                       min_similarity: float = 0.45) -> list[SimilarIncidentMatch]:
        found = []
        for incident_id, row in self._rows.items():
            if incident_id == exclude_incident_id:
                continue
            if only_open and row["status"] == "RESOLVED":
                continue
            score = _cosine(query_text, f"{row['title']}\n{row['raw_text']}")
            if score >= min_similarity:
                found.append(SimilarIncidentMatch(incident_id, row["title"], row["component"],
                                                  row["status"], score, row["raw_text"][:200]))
        return sorted(found, key=lambda m: m.similarity_score, reverse=True)[:limit]


class ExplodingStore(InMemorySemanticStore):
    def search_similar(self, *args, **kwargs):
        raise ConnectionError("pgvector no disponible")


class FakeLLM:
    """LLM determinista: veredicto fijo por `incident_id` candidato presente en el prompt."""

    def __init__(self, verdicts: Optional[dict[str, bool]] = None, error: Optional[Exception] = None):
        self.verdicts, self.error, self.calls = verdicts or {}, error, 0
        self._prompt = ""

    def with_structured_output(self, schema):
        assert schema is _VerificationOutput
        return self

    def invoke(self, prompt) -> _VerificationOutput:
        self.calls += 1
        if self.error:
            raise self.error
        # `prompt` es un string (API antigua) o una lista de mensajes LangChain
        # (`SystemMessage`/`HumanMessage`, API actual tras el endurecimiento V2).
        text = prompt if isinstance(prompt, str) else "\n".join(
            getattr(m, "content", str(m)) for m in prompt
        )
        decisions = [
            _VerifiedDuplicate(incident_id=i, is_duplicate=v,
                               reason="misma causa raíz" if v else "causa raíz distinta")
            for i, v in self.verdicts.items() if i in text
        ]
        return _VerificationOutput(decisions=decisions)


def _detector(store, llm, repo=None) -> LangGraphDuplicateDetector:
    repo = repo or SQLiteIncidentRepository(":memory:")
    return LangGraphDuplicateDetector(store, HeuristicDuplicateDetector(repo), llm=llm)


# --- Detección de duplicados --------------------------------------------------

PAYMENTS_A = "El gateway de pagos devuelve error 502 a todos los comercios"
PAYMENTS_B = "Pagos caídos: el gateway responde error 502 para todos los comercios"


def test_duplicado_parafraseado_inc_3101_vs_inc_3102():
    store = InMemorySemanticStore()
    store.index_incident("INC-3101", "Pagos caído", PAYMENTS_A, "payments-gateway", "OPEN")
    assert _cosine(PAYMENTS_B, f"Pagos caído\n{PAYMENTS_A}") > 0.5

    llm = FakeLLM({"INC-3101": True})
    result = _detector(store, llm).detect_open_duplicates(
        "INC-3102", "Pagos caídos", PAYMENTS_B, "payments-gateway:outage"
    )
    assert result.is_duplicate is True
    assert result.duplicate_of == ["INC-3101"]
    assert result.strategy == "llm_verified"
    assert llm.calls == 1


def test_rechaza_falso_positivo_redis_con_alta_similitud():
    store = InMemorySemanticStore()
    store.index_incident("INC-R1", "Redis lento", "redis latencia alta por eviction de claves en cache",
                         "redis", "OPEN")
    new_text = "redis latencia alta por fork de snapshot rdb en cache"
    assert _cosine(new_text, "Redis lento\nredis latencia alta por eviction de claves en cache") > 0.5

    llm = FakeLLM({"INC-R1": False})
    result = _detector(store, llm).detect_open_duplicates(
        "INC-R2", "Redis lento", new_text, "redis:latency"
    )
    assert result.is_duplicate is False
    assert result.duplicate_of == []
    assert result.candidate_ids == ["INC-R1"]
    assert result.strategy == "llm_verified"
    assert llm.calls == 1


def test_cortocircuito_sin_candidatos_no_llama_al_llm():
    store = InMemorySemanticStore()
    store.index_incident("INC-1", "Botón", "ajuste visual del botón de login", "web-ui", "OPEN")
    llm = FakeLLM({"INC-1": True})
    result = _detector(store, llm).detect_open_duplicates(
        "INC-9", "Base de datos", "postgres sin conexiones disponibles", "db:capacity"
    )
    assert result.strategy == "semantic_short_circuit"
    assert result.is_duplicate is False and result.candidate_ids == []
    assert llm.calls == 0


def _repo_con_incidente_misma_clave() -> SQLiteIncidentRepository:
    repo = SQLiteIncidentRepository(":memory:")
    repo.save_incident(Incident("INC-3101", "Pagos caído", "payments-gateway", "P0", "OPEN",
                                datetime(2026, 3, 2, 9, 0), None, "outage"))
    return repo


def test_fallback_automatico_cuando_el_llm_falla():
    store = InMemorySemanticStore()
    store.index_incident("INC-3101", "Pagos caído", PAYMENTS_A, "payments-gateway", "OPEN")
    llm = FakeLLM(error=TimeoutError("sin respuesta"))
    result = _detector(store, llm, _repo_con_incidente_misma_clave()).detect_open_duplicates(
        "INC-3102", "Pagos caídos", PAYMENTS_B, "payments-gateway:outage"
    )
    assert llm.calls == 1
    assert result.strategy == "heuristic_fallback"
    assert result.is_duplicate is True and result.duplicate_of == ["INC-3101"]


def test_fallback_automatico_cuando_el_store_falla():
    llm = FakeLLM({"INC-3101": True})
    result = _detector(ExplodingStore(), llm, _repo_con_incidente_misma_clave()) \
        .detect_open_duplicates("INC-3102", "t", PAYMENTS_B, "payments-gateway:outage")
    assert result.strategy == "heuristic_fallback" and result.duplicate_of == ["INC-3101"]
    assert llm.calls == 0


# --- Herramientas MCP (invocación directa) ------------------------------------

@pytest.fixture
def mcp_env():
    store = InMemorySemanticStore()
    service = create_incident_service("sqlite:///:memory:")
    tools = build_server(service, semantic_search=store).tool_functions
    return tools, store


def test_mcp_create_incident_y_search_similar_incidents(mcp_env):
    tools, store = mcp_env
    created = tools["create_incident"]("Pagos caído", PAYMENTS_A, incident_id="INC-3101",
                                       created_at="2026-03-02T09:00:00")
    assert created["incident"]["incident_id"] == "INC-3101"
    assert created["incident"]["status"] == "OPEN"

    incident = created["incident"]
    store.index_incident(incident["incident_id"], incident["title"], PAYMENTS_A,
                         incident["component"], incident["status"])
    store.index_incident("INC-OLD", "Pagos viejo", PAYMENTS_A, incident["component"], "RESOLVED")

    found = tools["search_similar_incidents"](PAYMENTS_B, min_similarity=0.5)
    assert found["total"] == 1
    match = found["matches"][0]
    assert match["incident_id"] == "INC-3101" and match["similarity_score"] > 0.5

    todos = tools["search_similar_incidents"](PAYMENTS_B, only_open=False, min_similarity=0.5)
    assert {m["incident_id"] for m in todos["matches"]} == {"INC-3101", "INC-OLD"}

    sin_propio = tools["search_similar_incidents"](
        PAYMENTS_B, exclude_incident_id="INC-3101", min_similarity=0.5
    )
    assert sin_propio == {"total": 0, "matches": []}


def test_mcp_search_similar_incidents_errores(mcp_env):
    tools, _ = mcp_env
    assert tools["search_similar_incidents"]("   ")["code"] == 400
    assert tools["search_similar_incidents"]("algo", limit=0)["code"] == 400

    sin_puerto = build_server(create_incident_service("sqlite:///:memory:")).tool_functions
    assert sin_puerto["search_similar_incidents"]("algo")["code"] == 503

    roto = build_server(create_incident_service("sqlite:///:memory:"),
                        semantic_search=ExplodingStore()).tool_functions
    assert roto["search_similar_incidents"]("algo")["code"] == 503


def test_dobles_cumplen_el_puerto_semantico():
    assert isinstance(InMemorySemanticStore(), IncidentSemanticSearchPort)


# --- Fronteras hexagonales -----------------------------------------------------

def test_ruff_fronteras_hexagonales_sin_errores():
    proc = subprocess.run([sys.executable, "-m", "ruff", "check", "src/"],
                          capture_output=True, text=True)
    if "No module named ruff" in proc.stderr:
        pytest.skip("ruff no está disponible en este intérprete")
    assert proc.returncode == 0, proc.stdout + proc.stderr
