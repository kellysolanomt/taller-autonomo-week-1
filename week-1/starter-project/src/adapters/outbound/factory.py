"""Fábrica del repositorio de salida: selecciona la implementación vía `DATABASE_URL`.

Cableado concreto de borde (Constitución, Artículo 2.5 / Principio II): el dominio y la
aplicación nunca conocen qué motor concreto hay detrás de `IncidentRepositoryPort`.
"""

import os
import sys
from typing import Optional

from src.adapters.outbound.langgraph_triage_agent import (
    LangGraphTriageAgent,
    RuleBasedTriageClassifier,
)
from src.adapters.outbound.observability import configure_mlflow_tracing
from src.adapters.outbound.postgres_repository import PostgresIncidentRepository
from src.adapters.outbound.sqlite_repository import SQLiteIncidentRepository
from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore
from src.application.ports import (
    IncidentRepositoryPort,
    IncidentSemanticSearchPort,
    TriageClassifierPort,
)
from src.application.services import IncidentService

_SQLITE_SCHEME = "sqlite:///"
_POSTGRESQL_SCHEME = "postgresql://"
_DEFAULT_DATABASE_URL = "sqlite:///:memory:"


def create_repository(database_url: str) -> IncidentRepositoryPort:
    """Construye el repositorio de incidentes a partir de un `database_url` explícito.

    Selecciona el adaptador exclusivamente por el esquema de la URL (H004, ADR-004):
    `postgresql://` → PostgreSQL vía `psycopg`; `sqlite:///` → SQLite de la biblioteca
    estándar. Cualquier otro esquema se rechaza de forma explícita, identificándolo (FR-007).
    """
    if database_url.startswith(_POSTGRESQL_SCHEME):
        return PostgresIncidentRepository(dsn=database_url)
    if database_url.startswith(_SQLITE_SCHEME):
        db_path = database_url[len(_SQLITE_SCHEME):]
        return SQLiteIncidentRepository(db_path=db_path)
    raise ValueError(
        f"Esquema de DATABASE_URL no soportado: {database_url!r}. "
        f"Solo se soportan '{_SQLITE_SCHEME}' y '{_POSTGRESQL_SCHEME}' en este corte (H004)."
    )


def get_incident_repository() -> IncidentRepositoryPort:
    """Construye el repositorio de incidentes a partir de la variable de entorno `DATABASE_URL`.

    Punto único que los adaptadores de entrada invocan; delega toda la lógica de
    selección en `create_repository` (Constitución, Principio II).
    """
    database_url = os.environ.get("DATABASE_URL", _DEFAULT_DATABASE_URL)
    return create_repository(database_url)


def create_incident_service(database_url: Optional[str] = None) -> IncidentService:
    """Construye `IncidentService` con el repositorio adecuado (punto único de cableado).

    Con `database_url` explícito usa `create_repository`; sin él, lee `DATABASE_URL` vía
    `get_incident_repository` (por defecto `sqlite:///:memory:`). Activa la trazabilidad MLflow
    solo si `MLFLOW_TRACING_ENABLED` lo pide (no-op por defecto).
    """
    configure_mlflow_tracing()
    resolved_url = (
        database_url
        if database_url is not None
        else os.environ.get("DATABASE_URL", _DEFAULT_DATABASE_URL)
    )
    repository = create_repository(resolved_url)
    semantic_search = create_semantic_search(resolved_url)
    return IncidentService(
        repository,
        triage_classifier=create_triage_classifier(resolved_url, semantic_search),
        semantic_index=semantic_search,
    )


def create_semantic_search(database_url: str) -> Optional[PgVectorIncidentSemanticStore]:
    """Construye la memoria semántica (pgvector): solo con `postgresql://` y `GEMINI_API_KEY`.

    Si no aplica devuelve `None`; si falla al construirse, avisa por `stderr` (no en silencio).
    """
    if not database_url.startswith(_POSTGRESQL_SCHEME) or not os.environ.get("GEMINI_API_KEY"):
        return None
    try:
        return PgVectorIncidentSemanticStore(dsn=database_url)
    except Exception as exc:  # noqa: BLE001 - sin historial el agente sigue clasificando
        print(f"[incidentops] memoria semántica no disponible: {exc}", file=sys.stderr)
        return None


def create_triage_classifier(
    database_url: str, semantic_search: Optional[IncidentSemanticSearchPort] = None
) -> TriageClassifierPort:
    """Resuelve el clasificador de triaje (ADR-006): agente con `GEMINI_API_KEY`, si no reglas.

    Con clave: `LangGraphTriageAgent` con `RuleBasedTriageClassifier("heuristic_fallback")` como
    respaldo; la búsqueda semántica (pgvector) solo se cablea con `postgresql://`, y si no está
    disponible el agente continúa sin historial. Sin clave: el agente está configurado pero no
    disponible, así que se usa el clasificador por reglas con `strategy="heuristic_fallback"`.
    """
    fallback = RuleBasedTriageClassifier(strategy="heuristic_fallback")
    if not os.environ.get("GEMINI_API_KEY"):
        return fallback

    return LangGraphTriageAgent(semantic_search=semantic_search, fallback=fallback)


_MCP_READONLY_ENABLED_VALUES = {"1", "true", "yes", "on"}


def is_mcp_readonly_enabled() -> bool:
    """Indica si el servidor MCP debe operar en modo solo lectura (V3, Semana 5).

    Lee `INCIDENTOPS_MCP_READONLY` (false por defecto, mismo estilo que
    `observability.is_mlflow_tracing_enabled`). Con la bandera activa, el adaptador de
    entrada MCP (`src/adapters/inbound/mcp_server.py`) debe impedir cualquier herramienta
    que escriba estado (hoy, `create_incident`), mitigando el riesgo de "confused deputy"
    / excessive agency: un cliente MCP comprometido o engañado no puede usar el servidor
    para persistir incidentes arbitrarios cuando solo se le habilitó para consultar.
    """
    return (
        os.environ.get("INCIDENTOPS_MCP_READONLY", "false").strip().lower()
        in _MCP_READONLY_ENABLED_VALUES
    )


def get_configured_api_key() -> Optional[str]:
    """Lee `INCIDENTOPS_API_KEY` (V4, spec 007 FR-006/FR-007).

    Vacía o no configurada → `None`: la API REST mantiene compatibilidad abierta (sin exigir
    `X-API-Key`), mismo criterio por defecto que `is_mcp_readonly_enabled`. Con un valor no
    vacío, el adaptador de entrada REST (`src/adapters/inbound/api/app.py`) exige que ese valor
    coincida exactamente con el encabezado `X-API-Key` en los endpoints de negocio.
    """
    value = os.environ.get("INCIDENTOPS_API_KEY", "").strip()
    return value or None
