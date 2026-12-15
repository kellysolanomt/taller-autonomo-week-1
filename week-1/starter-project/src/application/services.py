"""Casos de uso compartidos de triaje y resumen de incidentes activos (H001/H002).

Valida la forma de la solicitud de triaje una sola vez aquí (no en cada adaptador) y
delega la clasificación en el motor de dominio puro (`src.domain.triage_rules`). El
resumen de incidentes activos orquesta el puerto de salida (`IncidentRepositoryPort`)
y el calculador de SLA (`src.domain.sla_calculator`), sin reimplementar ninguna regla
de negocio: el repositorio solo persiste, el dominio solo calcula.
"""

import sys
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Optional, get_args

from src.application.ports import (
    IncidentRepositoryPort,
    IncidentSemanticSearchPort,
    TriageClassifierPort,
)
from src.domain.models import (
    Incident,
    IncidentStatus,
    SeverityLevel,
    SimilarIncidentMatch,
    SLAEvaluation,
    TeamName,
    TriageResult,
)
from src.domain.sla_calculator import evaluate_sla_status
from src.domain.triage_rules import classify_incident_report

MAX_INCIDENT_ID_LENGTH = 100
MAX_RAW_TEXT_LENGTH = 4000


class ValidationError(Exception):
    """Solicitud de triaje con campos vacíos o fuera de los límites permitidos."""


class IncidentNotFoundError(Exception):
    """El incidente solicitado no existe en el repositorio."""


class RepositoryNotConfiguredError(Exception):
    """No hay una memoria semántica (`IncidentSemanticSearchPort`) configurada para este servicio."""


@dataclass(frozen=True)
class CreatedIncident:
    """Incidente recién registrado junto con el triaje que decidió su clasificación."""

    incident: Incident
    triage: TriageResult


@dataclass(frozen=True)
class ActiveIncidentSummaryItem:
    """Detalle de un incidente activo dentro del resumen (data-model.md)."""

    incident_id: str
    title: str
    component: str
    severity: SeverityLevel
    status: IncidentStatus
    elapsed_minutes: int
    requires_escalation: bool


@dataclass(frozen=True)
class ActiveIncidentsSummary:
    """Resultado agregado del resumen de incidentes activos (data-model.md)."""

    total_active: int
    breached_count: int
    incidents: list[ActiveIncidentSummaryItem]


class IncidentService:
    """Casos de uso de triaje y resumen, reutilizables por cualquier adaptador de entrada."""

    def __init__(
        self,
        repository: IncidentRepositoryPort,
        triage_classifier: Optional[TriageClassifierPort] = None,
        semantic_index: Optional[IncidentSemanticSearchPort] = None,
    ) -> None:
        self._repository = repository
        self._triage_classifier = triage_classifier
        self._semantic_index = semantic_index

    @property
    def semantic_index(self) -> Optional[IncidentSemanticSearchPort]:
        """Memoria semántica inyectada (los adaptadores reutilizan la misma instancia)."""
        return self._semantic_index

    def check_health(self) -> bool:
        """Verifica la conectividad real con el repositorio inyectado (H004).

        Delega exactamente en `IncidentRepositoryPort.check_health()`; no añade ninguna
        regla de negocio ni transforma el resultado (data-model.md → `IncidentService.check_health()`).
        """
        return self._repository.check_health()

    def triage_incident(self, incident_id: str, raw_text: str) -> TriageResult:
        """Valida la solicitud y clasifica el reporte de incidente.

        Raises:
            ValidationError: si `incident_id` o `raw_text` están vacíos (tras
                `.strip()`) o exceden su longitud máxima permitida.
        """
        clean_incident_id = incident_id.strip()
        if not clean_incident_id:
            raise ValidationError("incident_id no puede estar vacío.")
        if len(clean_incident_id) > MAX_INCIDENT_ID_LENGTH:
            raise ValidationError(
                f"incident_id excede el máximo de {MAX_INCIDENT_ID_LENGTH} caracteres."
            )

        if not raw_text.strip():
            raise ValidationError("raw_text no puede estar vacío.")
        if len(raw_text) > MAX_RAW_TEXT_LENGTH:
            raise ValidationError(
                f"raw_text excede el máximo de {MAX_RAW_TEXT_LENGTH} caracteres."
            )

        if self._triage_classifier is None:
            return classify_incident_report(clean_incident_id, raw_text)
        return self._classify_with_safety_net(clean_incident_id, raw_text)

    def _classify_with_safety_net(self, incident_id: str, raw_text: str) -> TriageResult:
        """Usa el clasificador inyectado; ante fallo o salida inválida, respaldo determinista.

        Único punto de orquestación del respaldo (Constitución, Principio VI): REST, CLI y
        MCP heredan este comportamiento sin lógica propia.
        """
        if self._triage_classifier is None:
            raise RuntimeError(
                "_classify_with_safety_net requiere un triage_classifier configurado."
            )
        try:
            result = self._triage_classifier.classify(incident_id, raw_text)
        except Exception:  # noqa: BLE001 - cualquier fallo del clasificador degrada al respaldo
            return replace(
                classify_incident_report(incident_id, raw_text), strategy="heuristic_fallback"
            )
        if (
            result.severity not in get_args(SeverityLevel)
            or result.recommended_team not in get_args(TeamName)
        ):
            return replace(
                classify_incident_report(incident_id, raw_text),
                strategy="heuristic_fallback",
                similar_incident_ids=tuple(result.similar_incident_ids)[:3],
            )
        return result

    def get_active_incidents_summary(
        self, component_filter: Optional[str], reference_time: datetime
    ) -> ActiveIncidentsSummary:
        """Calcula el resumen de incidentes activos (total, incumplimientos y detalle).

        `reference_time` es siempre un argumento obligatorio: este método nunca lee el
        reloj del sistema (Constitución 1.2 / Principio I). El valor por defecto
        "instante de la consulta" (FR-013) se resuelve en el adaptador de entrada, no
        aquí. No valida `component_filter`: cualquier cadena es un filtro legal, incluida
        una que no coincida con ningún incidente activo (FR-008).
        """
        incidents = self._repository.list_active_incidents(component_filter)

        items: list[ActiveIncidentSummaryItem] = []
        breached_count = 0
        for incident in incidents:
            evaluation = evaluate_sla_status(incident, reference_time=reference_time)
            if evaluation.is_breached:
                breached_count += 1
            items.append(
                ActiveIncidentSummaryItem(
                    incident_id=incident.incident_id,
                    title=incident.title,
                    component=incident.component,
                    severity=incident.severity,
                    status=incident.status,
                    elapsed_minutes=evaluation.elapsed_minutes,
                    requires_escalation=evaluation.requires_escalation,
                )
            )

        return ActiveIncidentsSummary(
            total_active=len(items),
            breached_count=breached_count,
            incidents=items,
        )

    def create_incident(
        self, incident_id: str, title: str, raw_text: str, created_at: datetime
    ) -> CreatedIncident:
        """Registra un incidente nuevo en estado `OPEN`, clasificado por el motor de triaje.

        `incident_id` y `created_at` son obligatorios aquí: generar un identificador por
        defecto o leer el reloj del sistema es responsabilidad del adaptador de entrada
        (Constitución, Principio I). La severidad, el componente y el síntoma salen
        exclusivamente de `classify_incident_report` (vía `triage_incident`).

        Raises:
            ValidationError: si `title`, `incident_id` o `raw_text` son inválidos, o si
                ya existe un incidente con ese `incident_id` (no se sobrescribe).
        """
        if not title.strip():
            raise ValidationError("title no puede estar vacío.")
        triage = self.triage_incident(incident_id, raw_text)
        if self._repository.get_incident(triage.incident_id) is not None:
            raise ValidationError(f"Ya existe un incidente con incident_id {triage.incident_id!r}.")

        incident = Incident(
            incident_id=triage.incident_id,
            title=title.strip(),
            component=triage.component,
            severity=triage.severity,
            status="OPEN",
            created_at=created_at,
            symptom_category=triage.symptom_category,
        )
        self._repository.save_incident(incident)
        self._index_semantically(incident, raw_text)
        return CreatedIncident(incident=incident, triage=triage)

    def _index_semantically(self, incident: Incident, raw_text: str) -> None:
        """Indexa el incidente en la memoria semántica; un fallo avisa por stderr sin romper el registro."""
        if self._semantic_index is None:
            return
        try:
            self._semantic_index.index_incident(
                incident.incident_id, incident.title, raw_text, incident.component, incident.status
            )
        except Exception as exc:  # noqa: BLE001 - el registro ya está persistido
            print(
                f"[incidentops] no se pudo indexar {incident.incident_id} en la memoria semántica: {exc}",
                file=sys.stderr,
            )

    def search_similar_incidents(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        """Busca incidentes semánticamente parecidos usando la memoria semántica inyectada.

        Delega exactamente en `IncidentSemanticSearchPort.search_similar(...)`, sin
        reimplementar ninguna regla de similitud ni filtrado adicional (la memoria
        semántica concreta, p. ej. pgvector, decide el ordenamiento y el recorte).

        Raises:
            RepositoryNotConfiguredError: si no se inyectó una memoria semántica
                (`semantic_index=None`) al construir el servicio.
        """
        if self._semantic_index is None:
            raise RepositoryNotConfiguredError(
                "No hay una memoria semántica (IncidentSemanticSearchPort) configurada "
                "para este servicio."
            )
        return self._semantic_index.search_similar(
            query_text,
            limit=limit,
            only_open=only_open,
            exclude_incident_id=exclude_incident_id,
            min_similarity=min_similarity,
        )

    def evaluate_incident_sla(self, incident_id: str, reference_time: datetime) -> SLAEvaluation:
        """Evalúa el SLA de un incidente persistido delegando en el dominio.

        Raises:
            IncidentNotFoundError: si no existe un incidente con ese `incident_id`.
            ValueError: si `reference_time` (o las fechas del incidente) tienen `tzinfo`.
        """
        incident = self._repository.get_incident(incident_id.strip())
        if incident is None:
            raise IncidentNotFoundError(f"No existe un incidente con incident_id {incident_id!r}.")
        return evaluate_sla_status(incident, reference_time=reference_time)
