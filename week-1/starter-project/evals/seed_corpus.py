"""Siembra el corpus canónico de evaluación en el contenedor aislado `db-eval`.

Carga 8 incidentes de `data/sample_incidents.json` con metadatos canónicos fijos (la
"verdad de referencia", escrita a mano para no depender del clasificador evaluado) y los
persiste en `incidentops_eval` (`:5433`, perfil `eval` de `docker-compose.yml`).
`INC-1006` e `INC-1008` quedan fuera: se reservan como consultas de duplicación.

Ejecutar: `uv run --env-file .env python -m evals.seed_corpus`.
"""

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import psycopg
from psycopg import sql

from src.adapters.outbound.factory import create_repository
from src.adapters.outbound.pgvector_semantic_store import PgVectorIncidentSemanticStore
from src.application.ports import IncidentRepositoryPort, IncidentSemanticSearchPort
from src.domain.models import Incident, SeverityLevel, TeamName

DEFAULT_SAMPLE_PATH = Path(__file__).resolve().parent.parent / "data" / "sample_incidents.json"

# Consultas de duplicación: nunca forman parte del corpus sembrado.
RESERVED_DUPLICATE_QUERY_IDS = frozenset({"INC-1006", "INC-1008"})

# Bases operativas que la evaluación jamás puede tocar, aunque falte `DATABASE_URL`.
OPERATIONAL_DATABASE_NAMES = frozenset({"incidentops"})

_EVAL_DB_SUFFIX = "_eval"
_POSTGRESQL_SCHEME = "postgresql"
_DEFAULT_PG_PORT = 5432
# Orden de truncado: primero la memoria semántica, luego los incidentes.
_EVAL_TABLES = ("incident_embeddings", "incidents")


class UnsafeEvalDatabaseError(ValueError):
    """`EVAL_DATABASE_URL` ausente o apuntando a una base que no es de evaluación."""


@dataclass(frozen=True)
class CanonicalIncident:
    """Metadatos canónicos (verdad de referencia) de un incidente del corpus."""

    title: str
    component: str
    severity: SeverityLevel
    recommended_team: TeamName
    duplicate_group_key: str


@dataclass(frozen=True)
class SeedRecord:
    """Incidente listo para sembrar, con el texto crudo necesario para el embedding."""

    incident: Incident
    raw_text: str
    recommended_team: TeamName
    duplicate_group_key: str


CANONICAL_METADATA: dict[str, CanonicalIncident] = {
    "INC-1001": CanonicalIncident(
        "Gateway de pagos responde 502 en todos los cobros con tarjeta",
        "payments-gateway", "P0", "Backend-Core", "payments-gateway:outage",
    ),
    "INC-1002": CanonicalIncident(
        "Cuenta de usuario bloqueada tras intentos fallidos",
        "auth-identity", "P2", "Security-IAM", "auth-identity:access_blocked",
    ),
    "INC-1003": CanonicalIncident(
        "Dashboard de reportes históricos lento con más de 10k órdenes",
        "reporting-api", "P2", "Backend-Core", "reporting-api:latency",
    ),
    "INC-1004": CanonicalIncident(
        "Cambio de color del botón Exportar CSV",
        "frontend-ui", "P3", "Backend-Core", "frontend-ui:ui_cosmetic",
    ),
    "INC-1005": CanonicalIncident(
        "PostgreSQL primario al 94% de conexiones con timeouts",
        "database-cluster", "P1", "Data-DBA", "database-cluster:capacity",
    ),
    "INC-1007": CanonicalIncident(
        "Exposición de facturas de otra organización vía company_id",
        "auth-identity", "P0", "Security-IAM", "auth-identity:data_exposure",
    ),
    "INC-1009": CanonicalIncident(
        "Exportación mensual a Excel tarda cerca de 20 segundos",
        "reporting-api", "P2", "Backend-Core", "reporting-api:latency",
    ),
    "INC-1010": CanonicalIncident(
        "Certificado TLS de staging vence en 14 días",
        "infra-certificates", "P3", "Platform-SRE", "infra-certificates:cert_expiry",
    ),
}

CANONICAL_INCIDENT_IDS: tuple[str, ...] = tuple(CANONICAL_METADATA)

assert not RESERVED_DUPLICATE_QUERY_IDS & set(CANONICAL_INCIDENT_IDS), (
    "Las consultas de duplicación no pueden formar parte del corpus canónico."
)


def _db_identity(url: str) -> tuple[str, int, str]:
    """`(host, puerto, base)` normalizados, ignorando credenciales y parámetros."""
    parts = urlsplit(url)
    return (
        (parts.hostname or "").lower(),
        parts.port or _DEFAULT_PG_PORT,
        parts.path.lstrip("/"),
    )


def assert_safe_eval_dsn(eval_dsn: str, operational_url: Optional[str] = None) -> None:
    """Guarda de seguridad: `eval_dsn` debe ser PostgreSQL, terminar en `_eval` y no ser `db`.

    Lanza `UnsafeEvalDatabaseError` si apunta a una base operativa (por nombre o porque
    coincide con `operational_url`, literalmente o por host/puerto/base).
    """
    parts = urlsplit(eval_dsn)
    if parts.scheme != _POSTGRESQL_SCHEME:
        raise UnsafeEvalDatabaseError(
            f"EVAL_DATABASE_URL debe usar el esquema '{_POSTGRESQL_SCHEME}://' "
            f"(recibido: {parts.scheme or 'ninguno'!r})."
        )
    db_name = parts.path.lstrip("/")
    if db_name in OPERATIONAL_DATABASE_NAMES:
        raise UnsafeEvalDatabaseError(
            f"EVAL_DATABASE_URL apunta a la base operativa {db_name!r}; usa 'incidentops_eval'."
        )
    if not db_name.endswith(_EVAL_DB_SUFFIX):
        raise UnsafeEvalDatabaseError(
            f"El nombre de la base de evaluación debe terminar en '{_EVAL_DB_SUFFIX}' "
            f"(recibido: {db_name!r})."
        )
    if operational_url and (
        eval_dsn == operational_url or _db_identity(eval_dsn) == _db_identity(operational_url)
    ):
        raise UnsafeEvalDatabaseError(
            "EVAL_DATABASE_URL coincide con DATABASE_URL: la evaluación nunca usa la base operativa."
        )


def resolve_eval_database_url(environ: Mapping[str, str] = os.environ) -> str:
    """Lee y valida `EVAL_DATABASE_URL` (contenedor `db-eval`, `:5433/incidentops_eval`)."""
    eval_dsn = environ.get("EVAL_DATABASE_URL", "").strip()
    if not eval_dsn:
        raise UnsafeEvalDatabaseError(
            "Falta EVAL_DATABASE_URL (p. ej. "
            "postgresql://incidentops:incidentops@localhost:5433/incidentops_eval)."
        )
    assert_safe_eval_dsn(eval_dsn, environ.get("DATABASE_URL"))
    return eval_dsn


def reset_eval_tables(eval_dsn: str) -> list[str]:
    """Trunca `incident_embeddings` e `incidents` en `db-eval` si existen; devuelve las truncadas."""
    assert_safe_eval_dsn(eval_dsn, os.environ.get("DATABASE_URL"))
    with psycopg.connect(eval_dsn, autocommit=True) as conn:
        existing = [
            table
            for table in _EVAL_TABLES
            if conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0] is not None
        ]
        if existing:
            conn.execute(
                sql.SQL("TRUNCATE {}").format(
                    sql.SQL(", ").join(sql.Identifier(table) for table in existing)
                )
            )
    return existing


def load_canonical_incidents(sample_path: Path = DEFAULT_SAMPLE_PATH) -> list[SeedRecord]:
    """Selecciona los 8 incidentes canónicos del fixture con sus metadatos limpios."""
    with open(sample_path, encoding="utf-8") as fixture:
        raw_by_id = {item["id"]: item for item in json.load(fixture)}

    missing = [incident_id for incident_id in CANONICAL_INCIDENT_IDS if incident_id not in raw_by_id]
    if missing:
        raise ValueError(f"Faltan incidentes canónicos en {sample_path}: {', '.join(missing)}")

    records = []
    for incident_id in CANONICAL_INCIDENT_IDS:
        meta = CANONICAL_METADATA[incident_id]
        raw = raw_by_id[incident_id]
        records.append(
            SeedRecord(
                incident=Incident(
                    incident_id=incident_id,
                    title=meta.title,
                    component=meta.component,
                    severity=meta.severity,
                    status="OPEN",
                    created_at=datetime.fromisoformat(raw["created_at"]),
                    symptom_category=meta.duplicate_group_key.split(":", 1)[1],
                ),
                raw_text=raw["raw_text"],
                recommended_team=meta.recommended_team,
                duplicate_group_key=meta.duplicate_group_key,
            )
        )

    leaked = RESERVED_DUPLICATE_QUERY_IDS & {r.incident.incident_id for r in records}
    if leaked:
        raise ValueError(f"Consultas de duplicación filtradas al corpus: {sorted(leaked)}")
    return records


def load_seed_corpus(sample_path: Path = DEFAULT_SAMPLE_PATH) -> list[SeedRecord]:
    """Corpus a sembrar en `db-eval`: los 8 canónicos, sin `INC-1006` ni `INC-1008`."""
    return load_canonical_incidents(sample_path)


def seed_eval_corpus(
    repository: IncidentRepositoryPort,
    semantic_store: Optional[IncidentSemanticSearchPort] = None,
    sample_path: Path = DEFAULT_SAMPLE_PATH,
) -> list[str]:
    """Persiste (e indexa, si hay memoria semántica) el corpus canónico; devuelve sus IDs."""
    seeded = []
    for record in load_seed_corpus(sample_path):
        incident = record.incident
        repository.save_incident(incident)
        if semantic_store is not None:
            semantic_store.index_incident(
                incident.incident_id,
                incident.title,
                record.raw_text,
                incident.component,
                incident.status,
            )
        seeded.append(incident.incident_id)
    return seeded


def prepare_eval_environment() -> list[str]:
    """Valida `EVAL_DATABASE_URL`, limpia `db-eval` y siembra los 8 incidentes canónicos."""
    eval_dsn = resolve_eval_database_url()
    reset_eval_tables(eval_dsn)
    repository = create_repository(eval_dsn)
    try:
        store = PgVectorIncidentSemanticStore(dsn=eval_dsn)
        try:
            return seed_eval_corpus(repository, store)
        finally:
            store.close()
    finally:
        repository.conn.close()


def main() -> int:
    """Punto de entrada: siembra `db-eval` e imprime los IDs indexados."""
    missing = [name for name in ("GEMINI_API_KEY", "EVAL_DATABASE_URL") if not os.environ.get(name)]
    if missing:
        print(f"Faltan variables de entorno: {', '.join(missing)}", file=sys.stderr)
        return 1
    try:
        seeded = prepare_eval_environment()
    except UnsafeEvalDatabaseError as exc:
        print(f"EVAL_DATABASE_URL insegura: {exc}", file=sys.stderr)
        return 1
    except psycopg.OperationalError as exc:
        print(
            f"No se pudo conectar a db-eval ({exc}). "
            "¿Está levantado? docker compose --profile eval up -d db-eval",
            file=sys.stderr,
        )
        return 1

    print(f"Corpus de evaluación sembrado en db-eval ({len(seeded)} incidentes):")
    for incident_id in seeded:
        print(incident_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
