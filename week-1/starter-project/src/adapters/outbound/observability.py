"""Trazabilidad opt-in con MLflow para los agentes LangGraph (adaptador de salida).

Único punto de `src/` que conoce `mlflow`: dominio, aplicación y adaptadores de entrada lo
tienen prohibido por TID251 (Constitución, Principio II). `mlflow` se importa de forma perezosa
dentro de cada función, así que con `MLFLOW_TRACING_ENABLED=false` (por defecto) ni se carga.
Los diagnósticos van solo a `sys.stderr`: `stdout` es el canal JSON-RPC del servidor MCP.
"""

import json
import os
import sys
from typing import Any, Mapping, Optional

_ENABLED_VALUES = {"1", "true", "yes", "on"}
_AUTOLOG_CONFIGURED = False


def is_mlflow_tracing_enabled() -> bool:
    """Indica si la trazabilidad está activada vía `MLFLOW_TRACING_ENABLED` (false por defecto)."""
    return os.environ.get("MLFLOW_TRACING_ENABLED", "false").strip().lower() in _ENABLED_VALUES


def configure_mlflow_tracing(
    tracking_uri: Optional[str] = None, experiment_name: Optional[str] = None
) -> bool:
    """Activa `mlflow.langchain.autolog` una sola vez; no-op si la trazabilidad está apagada.

    Solo fija tracking URI/experimento si llegan por argumento o por `MLFLOW_TRACKING_URI` /
    `MLFLOW_EXPERIMENT_NAME`; si no, respeta lo que el llamador ya configuró (p. ej. las evals).
    Nunca propaga errores: la trazabilidad no puede tumbar el servicio. Devuelve si quedó activa.
    """
    global _AUTOLOG_CONFIGURED
    if not is_mlflow_tracing_enabled():
        return False
    if _AUTOLOG_CONFIGURED:
        return True
    try:
        import mlflow

        uri = tracking_uri or os.environ.get("MLFLOW_TRACKING_URI")
        if uri:
            mlflow.set_tracking_uri(uri)
        name = experiment_name or os.environ.get("MLFLOW_EXPERIMENT_NAME")
        if name:
            mlflow.set_experiment(name)
        mlflow.langchain.autolog(log_traces=True, silent=True)
    except Exception as exc:  # noqa: BLE001 - sin trazas el servicio sigue funcionando
        print(f"[incidentops] trazabilidad MLflow no disponible: {exc}", file=sys.stderr)
        return False
    _AUTOLOG_CONFIGURED = True
    return True


def _serialize_attribute(value: Any) -> Any:
    """Convierte un valor en algo que un span acepte: primitivo o cadena JSON."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple, dict)):
        try:
            return json.dumps(value, default=str, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def record_trace_attributes(attributes: Mapping[str, Any]) -> None:
    """Adjunta `attributes` serializados al span activo, si existe; nunca lanza errores."""
    if not attributes or not is_mlflow_tracing_enabled():
        return
    try:
        import mlflow

        span = mlflow.get_current_active_span()
        if span is None:
            return
        span.set_attributes(
            {str(key): _serialize_attribute(value) for key, value in attributes.items()}
        )
    except Exception:  # noqa: BLE001 - adjuntar atributos es best-effort
        return
