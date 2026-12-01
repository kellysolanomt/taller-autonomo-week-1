"""Pruebas de aceptación BDD de la spec 005: agente de triaje con fallback determinista.

100 % offline (Constitución, Principios V y VI): un doble en memoria de la búsqueda
semántica y un LLM falso determinista; sin red, claves de API ni Docker. Cada función
`test_bdd_*` corresponde 1:1 con un bloque gherkin de `specs/005-langgraph-triage-agent/spec.md`.
"""

import json
from types import SimpleNamespace
from typing import Optional

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from src.adapters.inbound.api.app import create_app
from src.adapters.inbound.cli import create_cli_app
from src.adapters.inbound.mcp_server import build_server
from src.adapters.outbound.factory import create_incident_service
from src.adapters.outbound.langgraph_triage_agent import (
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.application.ports import TriageClassifierPort
from src.application.services import IncidentService
from src.domain.models import SimilarIncidentMatch, TriageResult
from src.domain.triage_rules import classify_incident_report

ENDPOINT = "/api/v1/incidents/triage"
PARAPHRASED_TEXT = "Caída total de cobros en checkout: ningún cliente logra pagar."
VALID_SEVERITIES = {"P0", "P1", "P2", "P3"}
VALID_TEAMS = {"Backend-Core", "Platform-SRE", "Data-DBA", "Security-IAM"}


# --- dobles de prueba ----------------------------------------------------------
def _match(incident_id: str, status: str = "OPEN", score: float = 0.8) -> SimilarIncidentMatch:
    return SimilarIncidentMatch(
        incident_id=incident_id,
        title=f"Incidente {incident_id}",
        component="payments-gateway",
        status=status,
        similarity_score=score,
        snippet="fallas de cobro en el checkout",
    )


class FakeSemanticSearch:
    """Doble en memoria de `IncidentSemanticSearchPort`."""

    def __init__(self, matches=(), error: Optional[Exception] = None) -> None:
        self._matches = list(matches)
        self._error = error
        self.calls: list[dict] = []

    def index_incident(self, *args, **kwargs) -> None:  # pragma: no cover - no se usa
        pass

    def search_similar(
        self,
        query_text,
        limit=5,
        only_open=True,
        exclude_incident_id=None,
        min_similarity=0.45,
    ):
        self.calls.append(
            {
                "query_text": query_text,
                "limit": limit,
                "only_open": only_open,
                "exclude_incident_id": exclude_incident_id,
                "min_similarity": min_similarity,
            }
        )
        if self._error is not None:
            raise self._error
        return [
            m
            for m in self._matches
            if m.similarity_score >= min_similarity and m.incident_id != exclude_incident_id
        ][:limit]


class FakeStructuredLLM:
    """LLM falso determinista: `with_structured_output(...).invoke(...)` sin red."""

    def __init__(self, output=None, error: Optional[Exception] = None) -> None:
        self._output = output
        self._error = error
        self.calls = 0

    def with_structured_output(self, _schema):
        return self

    def invoke(self, _prompt):
        self.calls += 1
        if self._error is not None:
            raise self._error
        return self._output


def _llm_output(**overrides):
    base = {
        "severity": "P0",
        "component": "payments-gateway",
        "recommended_team": "Backend-Core",
        "duplicate_group_key": "payments-gateway:outage",
        "rationale": "Caída total de cobros con alcance global.",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _service(search=None, llm=None, repository=None) -> IncidentService:
    agent = LangGraphTriageAgent(
        semantic_search=search,
        fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback"),
        llm=llm,
    )
    return IncidentService(repository or SQLiteIncidentRepository(":memory:"), agent)


def _post(service: IncidentService, incident_id: str = "INC-9001", text: str = PARAPHRASED_TEXT):
    client = TestClient(create_app(service=service))
    return client.post(ENDPOINT, json={"incident_id": incident_id, "raw_text": text})


# --- Escenario 1 ---------------------------------------------------------------
def test_bdd_reporte_parafraseado_clasificado_con_historial():
    """
    Given un historial con un incidente similar de payments-gateway y el agente disponible,
    When se envía el reporte "caída total de cobros en checkout" (sin "502" ni "urgente"),
    Then 200 OK con severity P0, payments-gateway, Backend-Core, strategy langgraph_agent
    And similar_incident_ids contiene el incidente similar.
    """
    assert "502" not in PARAPHRASED_TEXT and "urgente" not in PARAPHRASED_TEXT.lower()
    service = _service(FakeSemanticSearch([_match("INC-3102")]), FakeStructuredLLM(_llm_output()))

    response = _post(service)

    assert response.status_code == 200
    body = response.json()
    assert body["severity"] == "P0"
    assert body["component"] == "payments-gateway"
    assert body["recommended_team"] == "Backend-Core"
    assert body["strategy"] == "langgraph_agent"
    assert body["similar_incident_ids"] == ["INC-3102"]


# --- Escenario 2 ---------------------------------------------------------------
def test_bdd_historial_incluye_abiertos_y_resueltos():
    """
    Given un incidente similar abierto y otro resuelto,
    When se envía el reporte de triaje,
    Then similar_incident_ids contiene ambos (máximo 3).
    """
    search = FakeSemanticSearch(
        [
            _match("INC-1", "OPEN"),
            _match("INC-2", "RESOLVED"),
            _match("INC-3", "OPEN"),
            _match("INC-4", "RESOLVED"),
        ]
    )
    service = _service(search, FakeStructuredLLM(_llm_output()))

    body = _post(service, incident_id="INC-9001").json()

    assert {"INC-1", "INC-2"} <= set(body["similar_incident_ids"])
    assert len(body["similar_incident_ids"]) <= 3
    assert search.calls[0]["only_open"] is False
    assert search.calls[0]["limit"] == 3
    assert search.calls[0]["min_similarity"] == 0.45
    assert search.calls[0]["exclude_incident_id"] == "INC-9001"


def test_historial_excluye_el_propio_incidente():
    """Soporte: el propio incident_id nunca aparece en similar_incident_ids (clarificación 4)."""
    search = FakeSemanticSearch([_match("INC-9001"), _match("INC-2")])
    service = _service(search, FakeStructuredLLM(_llm_output()))

    body = _post(service, incident_id="INC-9001").json()

    assert body["similar_incident_ids"] == ["INC-2"]


# --- Escenario 3 ---------------------------------------------------------------
def test_bdd_triaje_continua_sin_incidentes_similares():
    """
    Given un historial sin incidentes similares,
    When se envía el reporte de triaje,
    Then 200 OK, strategy langgraph_agent y similar_incident_ids vacía.
    """
    service = _service(FakeSemanticSearch([]), FakeStructuredLLM(_llm_output()))

    response = _post(service)

    assert response.status_code == 200
    assert response.json()["strategy"] == "langgraph_agent"
    assert response.json()["similar_incident_ids"] == []


def test_bdd_triaje_continua_con_busqueda_caida():
    """
    Given la búsqueda de incidentes similares no está disponible,
    When se envía el reporte de triaje,
    Then 200 OK con los campos de triaje y similar_incident_ids vacía.
    """
    search = FakeSemanticSearch(error=RuntimeError("índice caído"))
    service = _service(search, FakeStructuredLLM(_llm_output()))

    response = _post(service)

    assert response.status_code == 200
    body = response.json()
    for field in ("severity", "component", "recommended_team", "duplicate_group_key"):
        assert body[field]
    assert body["similar_incident_ids"] == []


# --- Escenario 4 ---------------------------------------------------------------
def test_bdd_sin_credencial_usa_respaldo_determinista():
    """
    Given no hay credencial configurada para el proveedor de modelos,
    When se envía el reporte de triaje,
    Then 200 OK, strategy heuristic_fallback y campos iguales al triaje por reglas.
    """
    service = _service(FakeSemanticSearch([]), llm=None)  # sin llm y sin GEMINI_API_KEY

    response = _post(service)

    expected = classify_incident_report("INC-9001", PARAPHRASED_TEXT)
    assert response.status_code == 200
    body = response.json()
    assert body["strategy"] == "heuristic_fallback"
    assert body["severity"] == expected.severity
    assert body["component"] == expected.component
    assert body["recommended_team"] == expected.recommended_team


# --- Escenario 5 ---------------------------------------------------------------
@pytest.mark.parametrize("error", [RuntimeError("proveedor caído"), TimeoutError("agotado")])
def test_bdd_error_o_timeout_del_proveedor_activa_respaldo(error):
    """
    Given el proveedor responde con error o excede el tiempo y la búsqueda sí devolvió similares,
    When se envía el reporte de triaje,
    Then 200 OK, strategy heuristic_fallback y similar_incident_ids conserva los IDs (máx. 3).
    """
    search = FakeSemanticSearch([_match("INC-1"), _match("INC-2")])
    service = _service(search, FakeStructuredLLM(error=error))

    response = _post(service)

    assert response.status_code == 200
    body = response.json()
    assert body["strategy"] == "heuristic_fallback"
    assert body["similar_incident_ids"] == ["INC-1", "INC-2"]


# --- Escenario 6 ---------------------------------------------------------------
@pytest.mark.parametrize(
    "overrides",
    [{"severity": "P9"}, {"recommended_team": "Equipo-Inexistente"}],
)
def test_bdd_salida_fuera_de_literales_activa_respaldo(overrides):
    """
    Given el agente propone una severity o un recommended_team inválidos,
    When se envía el reporte de triaje,
    Then 200 OK, strategy heuristic_fallback y valores válidos.
    """
    service = _service(FakeSemanticSearch([]), FakeStructuredLLM(_llm_output(**overrides)))

    response = _post(service)

    assert response.status_code == 200
    body = response.json()
    assert body["strategy"] == "heuristic_fallback"
    assert body["severity"] in VALID_SEVERITIES
    assert body["recommended_team"] in VALID_TEAMS


# --- Escenario 7 ---------------------------------------------------------------
EMPTY_CASES = [("  ", "texto"), ("INC-1", "   "), ("", "texto"), ("INC-1", "")]


def _guarded_service():
    search = FakeSemanticSearch([_match("INC-1")])
    llm = FakeStructuredLLM(_llm_output())
    return _service(search, llm), search, llm


@pytest.mark.parametrize(("incident_id", "raw_text"), EMPTY_CASES)
def test_bdd_entradas_vacias_rechazadas_api(incident_id, raw_text):
    """
    Given un reporte con incident_id o raw_text vacío o solo espacios,
    When se envía el reporte de triaje,
    Then 422 y no se consulta el historial ni el proveedor.
    """
    service, search, llm = _guarded_service()

    response = _post(service, incident_id=incident_id, text=raw_text)

    assert response.status_code == 422
    assert search.calls == [] and llm.calls == 0


@pytest.mark.parametrize(("incident_id", "raw_text"), EMPTY_CASES)
def test_bdd_entradas_vacias_rechazadas_cli(incident_id, raw_text):
    """
    Given un reporte con incident_id o raw_text vacío o solo espacios,
    When se ejecuta el comando de triaje,
    Then salida 1 y {"error": ...} en stderr, sin consultar historial ni proveedor.
    """
    service, search, llm = _guarded_service()
    runner = CliRunner()

    result = runner.invoke(
        create_cli_app(service), ["triage", "--incident-id", incident_id, "--raw-text", raw_text]
    )

    assert result.exit_code == 1
    assert "error" in json.loads(result.stderr)
    assert search.calls == [] and llm.calls == 0


@pytest.mark.parametrize(("incident_id", "raw_text"), EMPTY_CASES)
def test_bdd_entradas_vacias_rechazadas_mcp(incident_id, raw_text):
    """
    Given un reporte con incident_id o raw_text vacío o solo espacios,
    When se invoca la herramienta de triaje MCP,
    Then se devuelve {"error", "code": 400} sin consultar historial ni proveedor.
    """
    service, search, llm = _guarded_service()
    tools = build_server(service).tool_functions

    result = tools["triage_incident"](incident_id, raw_text)

    assert result["code"] == 400 and "error" in result
    assert search.calls == [] and llm.calls == 0


# --- Escenario 8 ---------------------------------------------------------------
def test_bdd_paridad_rest_cli_mcp_campos_nuevos():
    """
    Given el mismo reporte y el mismo historial,
    When se usa POST /api/v1/incidents/triage, el comando triage y las herramientas MCP
    triage_incident y create_incident,
    Then los cuatro devuelven los mismos strategy y similar_incident_ids (lista JSON).
    """

    def build():
        return _service(FakeSemanticSearch([_match("INC-3102")]), FakeStructuredLLM(_llm_output()))

    rest = _post(build()).json()
    cli = CliRunner().invoke(
        create_cli_app(build()),
        ["triage", "--incident-id", "INC-9001", "--raw-text", PARAPHRASED_TEXT],
    )
    assert cli.exit_code == 0
    cli_body = json.loads(cli.stdout)
    tools = build_server(build()).tool_functions
    mcp_triage = tools["triage_incident"]("INC-9001", PARAPHRASED_TEXT)
    mcp_create = tools["create_incident"]("Caída de cobros", PARAPHRASED_TEXT, "INC-9001")

    for body in (rest, cli_body, mcp_triage, mcp_create["triage"]):
        assert body["strategy"] == "langgraph_agent"
        assert isinstance(body["similar_incident_ids"], list)
        assert body["similar_incident_ids"] == ["INC-3102"]
    assert mcp_create["triage_strategy"] == "langgraph_agent"
    assert json.dumps(mcp_create["triage"])  # serializable como JSON


# --- Escenario 9 ---------------------------------------------------------------
def test_bdd_compatibilidad_hacia_atras():
    """
    Given un consumidor que solo lee los campos de contrato previos,
    When se envía un reporte de triaje,
    Then esos campos siguen presentes y los nuevos solo se añaden.
    """
    legacy = TriageResult(
        incident_id="INC-1",
        severity="P0",
        component="payments-gateway",
        rationale="r",
        recommended_team="Backend-Core",
        duplicate_group_key="payments-gateway:outage",
    )
    assert legacy.strategy == "heuristic" and legacy.similar_incident_ids == ()

    service = IncidentService(SQLiteIncidentRepository(":memory:"))  # sin clasificador
    response = TestClient(create_app(service=service)).post(
        ENDPOINT, json={"incident_id": "INC-1", "raw_text": PARAPHRASED_TEXT}
    )
    body = response.json()
    for field in (
        "incident_id", "severity", "component", "rationale",
        "recommended_team", "duplicate_group_key",
    ):
        assert field in body
    assert body["strategy"] == "heuristic"
    assert body["similar_incident_ids"] == []


# --- pruebas de soporte (no BDD) -----------------------------------------------
class _BrokenClassifier:
    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        raise RuntimeError("clasificador roto")


def test_red_de_seguridad_del_servicio_ante_clasificador_defectuoso():
    """El servicio contiene el fallo de cualquier clasificador y usa las reglas (FR-004)."""
    assert isinstance(_BrokenClassifier(), TriageClassifierPort)
    service = IncidentService(SQLiteIncidentRepository(":memory:"), _BrokenClassifier())

    result = service.triage_incident("INC-1", PARAPHRASED_TEXT)

    assert result.strategy == "heuristic_fallback"
    assert result.severity in VALID_SEVERITIES


def test_fabrica_sin_clave_usa_respaldo(monkeypatch):
    """Sin GEMINI_API_KEY la fábrica cablea el respaldo; con clave, el agente (sin red)."""
    service = create_incident_service("sqlite:///:memory:")
    assert service.triage_incident("INC-1", PARAPHRASED_TEXT).strategy == "heuristic_fallback"

    monkeypatch.setenv("GEMINI_API_KEY", "clave-ficticia")
    service = create_incident_service("sqlite:///:memory:")
    assert isinstance(service._triage_classifier, LangGraphTriageAgent)


class _IndiceFalso:
    """Doble de `IncidentSemanticSearchPort` que registra las indexaciones (o falla a propósito)."""

    def __init__(self, falla: bool = False) -> None:
        self.indexados: list[tuple] = []
        self._falla = falla

    def index_incident(self, incident_id, title, raw_text, component, status) -> None:
        if self._falla:
            raise RuntimeError("pgvector caído")
        self.indexados.append((incident_id, title, raw_text, component, status))

    def search_similar(self, *args, **kwargs):
        return []


def test_create_incident_indexa_en_memoria_semantica():
    """Registrar un incidente lo indexa para que el agente lo recupere como histórico."""
    from datetime import datetime

    indice = _IndiceFalso()
    service = IncidentService(
        SQLiteIncidentRepository(db_path=":memory:"), semantic_index=indice
    )

    service.create_incident("INC-1", "Pagos caídos", PARAPHRASED_TEXT, datetime(2026, 3, 2, 9, 0))

    assert [i[0] for i in indice.indexados] == ["INC-1"]
    assert indice.indexados[0][4] == "OPEN"


def test_create_incident_no_falla_si_indexar_falla(capsys):
    """Un fallo del índice no rompe el registro y se avisa por stderr (nunca por stdout)."""
    from datetime import datetime

    repo = SQLiteIncidentRepository(db_path=":memory:")
    service = IncidentService(repo, semantic_index=_IndiceFalso(falla=True))

    service.create_incident("INC-1", "Pagos caídos", PARAPHRASED_TEXT, datetime(2026, 3, 2, 9, 0))

    captured = capsys.readouterr()
    assert repo.get_incident("INC-1") is not None
    assert "INC-1" in captured.err and captured.out == ""
