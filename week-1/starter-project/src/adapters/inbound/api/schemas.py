"""Esquemas Pydantic del adaptador REST: solo forma de entrada/salida, sin reglas de negocio."""

from pydantic import BaseModel, Field

from src.domain.models import (
    ImpactScope,
    IncidentStatus,
    SeverityLevel,
    SymptomCategory,
    TeamName,
)

# Límites de transporte HTTP (V4, spec 007 FR-009): defensa adicional de forma, independiente
# de la validación de negocio (vacíos/espacios) que sigue viviendo solo en `IncidentService`.
MAX_INCIDENT_ID_LENGTH = 64
MAX_TITLE_LENGTH = 200
MAX_RAW_TEXT_LENGTH = 4000


class TriageRequestSchema(BaseModel):
    """Cuerpo de la solicitud `POST /api/v1/incidents/triage`."""

    incident_id: str = Field(max_length=MAX_INCIDENT_ID_LENGTH)
    raw_text: str = Field(max_length=MAX_RAW_TEXT_LENGTH)


class TriageResponseSchema(BaseModel):
    """Respuesta exitosa, en snake_case, con los campos de `TriageResult`."""

    incident_id: str
    severity: SeverityLevel
    component: str
    rationale: str
    recommended_team: TeamName
    duplicate_group_key: str
    symptom_category: SymptomCategory
    impact_scope: ImpactScope
    consistency_ratio: float
    strategy: str = "heuristic"
    similar_incident_ids: list[str] = []


class ActiveIncidentItemSchema(BaseModel):
    """Un incidente activo dentro del detalle de `GET /api/v1/incidents/summary`."""

    incident_id: str
    title: str
    component: str
    severity: SeverityLevel
    status: IncidentStatus
    elapsed_minutes: int
    requires_escalation: bool


class ActiveIncidentsSummaryResponseSchema(BaseModel):
    """Respuesta de `GET /api/v1/incidents/summary`."""

    total_active: int
    breached_count: int
    incidents: list[ActiveIncidentItemSchema]


class HealthResponseSchema(BaseModel):
    """Respuesta de `GET /health` (H004): `status` "ok"/"error", `database` "connected"/"unavailable"."""

    status: str
    database: str
