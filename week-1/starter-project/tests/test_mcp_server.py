"""Pruebas unitarias iniciales del adaptador MCP con repositorio SQLite en memoria."""

import ast
from pathlib import Path

import pytest

from src.adapters.inbound.mcp_server import build_server
from src.adapters.outbound.factory import create_incident_service

MCP_SOURCE = Path("src/adapters/inbound/mcp_server.py")
OUTAGE_TEXT = "El gateway de pagos devuelve HTTP 502 para todos los comercios."
EXPECTED_TOOLS = {
    "triage_incident",
    "create_incident",
    "get_active_incidents_summary",
    "evaluate_incident_sla",
    "check_health",
    "search_similar_incidents",
}


@pytest.fixture
def tools():
    service = create_incident_service("sqlite:///:memory:")
    return build_server(service).tool_functions


def test_expone_las_seis_herramientas(tools):
    assert set(tools) == EXPECTED_TOOLS


def test_triage_incident_devuelve_json_limpio(tools):
    result = tools["triage_incident"]("INC-1", OUTAGE_TEXT)
    assert result["severity"] == "P0"
    assert result["incident_id"] == "INC-1"


def test_triage_incident_texto_vacio_es_400(tools):
    assert tools["triage_incident"]("INC-1", "  ")["code"] == 400


def test_create_incident_persiste_y_evalua_sla(tools):
    created = tools["create_incident"](
        "Pagos caído", OUTAGE_TEXT, incident_id="INC-2", created_at="2026-03-02T09:00:00"
    )
    assert created["incident"]["status"] == "OPEN"
    assert created["incident"]["created_at"] == "2026-03-02T09:00:00"

    sla = tools["evaluate_incident_sla"]("INC-2", "2026-03-02T11:00:00")
    assert sla["elapsed_minutes"] == 120
    assert sla["is_breached"] is True

    summary = tools["get_active_incidents_summary"](None, "2026-03-02T11:00:00")
    assert summary["total_active"] == 1
    assert summary["breached_count"] == 1


def test_create_incident_duplicado_es_400(tools):
    tools["create_incident"]("T", OUTAGE_TEXT, incident_id="INC-3")
    assert tools["create_incident"]("T", OUTAGE_TEXT, incident_id="INC-3")["code"] == 400


def test_evaluate_incident_sla_inexistente_es_404(tools):
    assert tools["evaluate_incident_sla"]("NO-EXISTE")["code"] == 404


def test_fecha_invalida_o_con_zona_es_400(tools):
    assert tools["get_active_incidents_summary"](None, "no-es-fecha")["code"] == 400
    assert tools["get_active_incidents_summary"](None, "2026-03-02T10:00:00+00:00")["code"] == 400


def test_resumen_vacio(tools):
    result = tools["get_active_incidents_summary"]("nada", "2026-03-02T10:00:00")
    assert result == {"total_active": 0, "breached_count": 0, "incidents": []}


def test_check_health_ok(tools):
    assert tools["check_health"]() == {"status": "ok", "database": "connected"}


def test_cero_print_a_stdout():
    tree = ast.parse(MCP_SOURCE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "print":
            assert any(kw.arg == "file" for kw in node.keywords), f"print sin file= en línea {node.lineno}"


def test_docstrings_completos(tools):
    for name, fn in tools.items():
        doc = fn.__doc__ or ""
        assert len(doc.strip().splitlines()) > 5, name
        for section in ("Funcionamiento y efectos", "Args:", "Returns:", "Errors:"):
            assert section in doc, f"{name} sin sección {section!r}"
