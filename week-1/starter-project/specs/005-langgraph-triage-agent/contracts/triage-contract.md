# Contrato de triaje enriquecido (REST, CLI, MCP)

Cambios **solo aditivos** sobre H001 (`specs/001-triage-endpoint-manual.md`) y la herramienta MCP de ADR-005.

## REST — `POST /api/v1/incidents/triage`

Solicitud (sin cambios): `{"incident_id": "...", "raw_text": "..."}`.

Respuesta 200:

```json
{
  "incident_id": "INC-9001",
  "severity": "P0",
  "component": "payments-gateway",
  "rationale": "...",
  "recommended_team": "Backend-Core",
  "duplicate_group_key": "payments-gateway:outage",
  "symptom_category": "outage",
  "impact_scope": "global",
  "consistency_ratio": 1.0,
  "strategy": "langgraph_agent",
  "similar_incident_ids": ["INC-3102", "INC-2877"]
}
```

Errores: `422` si `incident_id` o `raw_text` están vacíos o solo con espacios (sin invocar agente ni búsqueda).

## CLI — `triage --incident-id <id> --raw-text "<texto>"`

stdout: el mismo JSON, con `similar_incident_ids` como lista. Salida 0. Validación fallida:
`{"error": "..."}` en stderr, salida 1.

## MCP

`triage_incident(incident_id, raw_text)` devuelve el mismo objeto. `create_incident(...)` devuelve:

```json
{
  "incident": {"incident_id": "...", "...": "..."},
  "triage": {"...": "...", "strategy": "heuristic_fallback", "similar_incident_ids": []},
  "triage_strategy": "heuristic_fallback"
}
```

Errores: `{"error": "...", "code": 400}` (entradas vacías), `503` (persistencia). Los docstrings de
ambas herramientas documentan `strategy`, `similar_incident_ids`, el rol de la memoria semántica
(historial abierto y resuelto, máx. 3, similitud ≥ 0.45) y el fallback determinista.
Diagnósticos solo a `stderr`.

## Valores válidos

- `severity`: `P0`, `P1`, `P2`, `P3`.
- `recommended_team`: `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`.
- `strategy`: `heuristic`, `langgraph_agent`, `heuristic_fallback`.
