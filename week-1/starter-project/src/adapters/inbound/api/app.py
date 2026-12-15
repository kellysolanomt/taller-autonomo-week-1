"""Adaptador de entrada REST (FastAPI): traduce HTTP a los casos de uso compartidos."""

import hmac
import sys
from dataclasses import asdict
from datetime import datetime
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

from src.adapters.inbound.api.schemas import (
    ActiveIncidentsSummaryResponseSchema,
    HealthResponseSchema,
    TriageRequestSchema,
    TriageResponseSchema,
)
from src.adapters.outbound.factory import create_incident_service, get_configured_api_key
from src.application.services import IncidentService, ValidationError

_GENERIC_ERROR_MESSAGE = "Error interno inesperado al procesar la solicitud."


def _verify_optional_api_key(x_api_key: Optional[str] = Header(None)) -> None:
    """Exige `X-API-Key` solo si `INCIDENTOPS_API_KEY` está configurada (V4, FR-006/FR-007).

    Sin configurar: no hace nada (compatibilidad abierta, igual que antes de este hito).
    Configurada: compara en tiempo constante (`hmac.compare_digest`) contra el encabezado;
    sin coincidencia o sin encabezado, responde 401 antes de ejecutar cualquier lógica de
    negocio. `GET /health` no declara esta dependencia (FR-008): permanece siempre público.
    """
    configured_key = get_configured_api_key()
    if configured_key is None:
        return
    if x_api_key is None or not hmac.compare_digest(x_api_key, configured_key):
        raise HTTPException(status_code=401, detail="Credencial inválida o ausente.")


def create_app(service: Optional[IncidentService] = None) -> FastAPI:
    """Construye la aplicación FastAPI con sus rutas, aisladas del dominio."""
    app = FastAPI(title="IncidentOps - Triaje y Resumen de Incidentes")
    service = service or create_incident_service()

    @app.exception_handler(Exception)
    def handle_unexpected_error(_request, exc: Exception) -> JSONResponse:
        # El detalle real solo se imprime al proceso (stderr); el cliente nunca recibe el
        # mensaje de la excepción, un stacktrace ni cadenas de conexión (FR-010/RNF-002).
        print(f"[incidentops] error interno no controlado: {exc}", file=sys.stderr)
        return JSONResponse(status_code=500, content={"error": _GENERIC_ERROR_MESSAGE})

    @app.exception_handler(HTTPException)
    def handle_http_exception(_request, exc: HTTPException) -> JSONResponse:
        # Unifica el cuerpo de cualquier HTTPException (hoy, solo el 401 de
        # _verify_optional_api_key) con la misma forma {"error": "..."} que ya usan los
        # rechazos 422/500 de este adaptador, en vez del {"detail": "..."} por defecto de
        # FastAPI/Starlette.
        return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})

    @app.post(
        "/api/v1/incidents/triage",
        response_model=TriageResponseSchema,
        dependencies=[Depends(_verify_optional_api_key)],
    )
    def triage(request: TriageRequestSchema) -> TriageResponseSchema:
        try:
            result = service.triage_incident(request.incident_id, request.raw_text)
        except ValidationError as exc:
            return JSONResponse(status_code=422, content={"error": str(exc)})
        return TriageResponseSchema(**asdict(result))

    @app.get("/health")
    def health() -> JSONResponse:
        if service.check_health():
            return JSONResponse(
                status_code=200,
                content=HealthResponseSchema(status="ok", database="connected").model_dump(),
            )
        return JSONResponse(
            status_code=503,
            content=HealthResponseSchema(status="error", database="unavailable").model_dump(),
        )

    @app.get(
        "/api/v1/incidents/summary",
        response_model=ActiveIncidentsSummaryResponseSchema,
        dependencies=[Depends(_verify_optional_api_key)],
    )
    def summary(
        component: Optional[str] = None,
        reference_time: Optional[datetime] = None,
    ) -> ActiveIncidentsSummaryResponseSchema:
        # El reloj del sistema solo se lee aquí, en el borde (research.md, Decisión 3);
        # IncidentService.get_active_incidents_summary nunca lo lee internamente.
        effective_reference_time = reference_time or datetime.now()
        try:
            result = service.get_active_incidents_summary(component, effective_reference_time)
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"error": str(exc)})
        return ActiveIncidentsSummaryResponseSchema(
            total_active=result.total_active,
            breached_count=result.breached_count,
            incidents=[asdict(item) for item in result.incidents],
        )

    return app


app = create_app()
