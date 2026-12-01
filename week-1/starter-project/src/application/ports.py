"""Puerto de salida de persistencia, consumido por `IncidentService` y la aplicación.

Define el contrato que cualquier adaptador de salida (SQLite hoy, una base relacional
dedicada en H004) debe cumplir. La aplicación y el dominio solo conocen este `Protocol`,
nunca una implementación concreta.
"""

from typing import Optional, Protocol, runtime_checkable

from src.domain.models import (
    DuplicateDetectionResult,
    Incident,
    IncidentStatus,
    SimilarIncidentMatch,
    TriageResult,
)


@runtime_checkable
class IncidentRepositoryPort(Protocol):
    """Puerto de salida de persistencia de incidentes."""

    def save_incident(self, incident: Incident) -> None:
        """Crea o reemplaza un incidente."""

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        """Obtiene un incidente por su identificador, o `None` si no existe."""

    def find_open_duplicates(self, component: str, symptom_category: str) -> list[Incident]:
        """Incidentes activos que comparten `<component>:<symptom_category>` (preparación H003)."""

    def list_active_incidents(self, component_filter: Optional[str] = None) -> list[Incident]:
        """Incidentes en estado `OPEN` o `IN_PROGRESS`, opcionalmente acotados a un componente."""

    def check_health(self) -> bool:
        """Verifica la conectividad con el almacenamiento subyacente (preparación H004)."""


@runtime_checkable
class IncidentSemanticSearchPort(Protocol):
    """Puerto de salida de búsqueda semántica sobre incidentes."""

    def index_incident(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        component: str,
        status: IncidentStatus,
    ) -> None:
        """Indexa (o reindexa) un incidente para que pueda recuperarse por similitud."""

    def search_similar(
        self,
        query_text: str,
        limit: int = 5,
        only_open: bool = True,
        exclude_incident_id: Optional[str] = None,
        min_similarity: float = 0.45,
    ) -> list[SimilarIncidentMatch]:
        """Incidentes similares a `query_text`, ordenados por similitud descendente.

        Descarta los de `similarity_score < min_similarity`, excluye `exclude_incident_id`
        y, con `only_open=True`, omite los `RESOLVED`. Devuelve como máximo `limit`.
        """


@runtime_checkable
class TriageClassifierPort(Protocol):
    """Puerto de salida de clasificación de triaje (ADR-006).

    Recibe entradas ya validadas por `IncidentService`; puede lanzar excepciones, que el
    servicio contiene con el respaldo determinista.
    """

    def classify(self, incident_id: str, raw_text: str) -> TriageResult:
        """Clasifica un reporte de incidente y devuelve su triaje."""


@runtime_checkable
class DuplicateDetectorPort(Protocol):
    """Puerto de salida de detección de duplicados abiertos."""

    def detect_open_duplicates(
        self,
        incident_id: str,
        title: str,
        raw_text: str,
        duplicate_group_key: str,
    ) -> DuplicateDetectionResult:
        """Evalúa si el incidente duplica alguno abierto (clave `<component>:<symptom>` + texto)."""
