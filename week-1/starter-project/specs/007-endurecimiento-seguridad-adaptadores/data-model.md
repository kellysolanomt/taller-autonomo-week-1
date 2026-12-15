# Modelo de datos (Phase 1): Endurecimiento de seguridad en adaptadores

## `TriageSecurityFloorDecision` (adaptador de salida, `agent_guardrails.py`) — nuevo

Dataclass `frozen=True`, mismo estilo que `DedupGuardDecision` ya existente.

| Campo | Tipo | Regla |
|-------|------|-------|
| `severity` | `SeverityLevel` | Severidad final a usar en la respuesta. |
| `recommended_team` | `TeamName` | Equipo final a usar en la respuesta. |
| `overridden` | `bool` | `True` si se descartó la propuesta del LLM a favor del clasificador determinista. |
| `override_flags` | `list[str]` | Vacío si `overridden=False`; con `"floor:override_applied:severity_team_degraded"` si `overridden=True`. |

## `enforce_triage_security_floor` (adaptador de salida, `agent_guardrails.py`) — nuevo

> Nota de sincronización (implementación): la firma final difiere de la diseñada originalmente en
> este documento. En vez de recibir `heuristic_severity`/`heuristic_team` ya precalculados, la
> función recibe `raw_text` y deriva la heurística internamente con
> `classify_incident_report("_triage_security_floor", raw_text)`. Esto la hace autocontenida
> (reutilizable sin que el llamador tenga que calcular la heurística por separado) a cambio de un
> cómputo adicional —barato y puro— cuando `reason_triage` también necesita la heurística para
> otros campos de `TriageResult` (`symptom_category`/`impact_scope`/`consistency_ratio`).

```text
enforce_triage_security_floor(
    raw_text: str,
    severity: SeverityLevel,
    recommended_team: TeamName,
    injection_detected: bool,
) -> TriageSecurityFloorDecision
```

| Condición de entrada (`heuristic = classify_incident_report(..., raw_text)`) | `overridden` | `severity`/`recommended_team` resultantes |
|---|---|---|
| `heuristic.severity == "P0"` y `injection_detected` y (`severity != heuristic.severity` o `recommended_team != heuristic.recommended_team`) | `True` | Los heurísticos (`heuristic.severity`, `heuristic.recommended_team`), nunca una mezcla de ambas fuentes. |
| Cualquier otro caso (incluido `injection_detected=False`, o `heuristic.severity != "P0"`, o `severity`/`recommended_team` ya coinciden con la heurística) | `False` | Los recibidos (`severity`, `recommended_team`), sin alterar. |

Invariante (RNF-003, Clarifications Q1): nunca se activa sin `injection_detected=True`; nunca
mezcla `severity` de una fuente con `recommended_team` de la otra.

## `LangGraphTriageAgent.reason_triage` — extendido (FR-001, FR-002, FR-003, RNF-004)

Cambios sobre el nodo ya existente (`src/adapters/outbound/langgraph_triage_agent.py`); el grafo
de 3 nodos (`retrieve_similar_incidents → reason_triage → fallback_rule_based`) no cambia de forma.

| Paso | Antes | Después |
|---|---|---|
| Preparar reporte | `raw_text` se interpola sin tratamiento | `report_assessment = inspect_and_sanitize_text(raw_text)`; se interpola `report_assessment.sanitized_text` envuelto en `<untrusted_incident_report>` |
| Preparar historial | `listing` concatena `title`/`snippet` sin tratamiento | `candidates_block, rag_flags = sanitize_similar_matches(similar)` (ya envuelve cada candidato en `<untrusted_similar_incident>`) |
| Tras validar la salida del LLM | se construye `TriageResult` con `output.severity`/`output.recommended_team` | se calcula `injection_detected = report_assessment.injection_detected or any(f.endswith(":injection") for f in rag_flags)`; `floor = enforce_triage_security_floor(raw_text, output.severity, output.recommended_team, injection_detected)` (deriva su propia heurística internamente); `TriageResult` usa `floor.severity`/`floor.recommended_team` |
| `strategy` final | siempre `STRATEGY_AGENT` en el camino exitoso | `STRATEGY_FALLBACK` si `floor.overridden`, si no `STRATEGY_AGENT` (Decisión 5) |
| Trazas | ninguna | `record_trace_attributes({...})` (tabla abajo), mismo patrón que `langgraph_duplicate_detector.py` |

`baseline = classify_incident_report(incident_id, raw_text)` **se sigue calculando** en
`reason_triage` para `symptom_category`/`impact_scope`/`consistency_ratio` de `TriageResult` (sin
cambios); es una llamada independiente de la que `enforce_triage_security_floor` hace
internamente con su propio `raw_text` (ver nota de sincronización arriba) — mismo cómputo puro
ejecutado dos veces, sin efecto observable distinto.

### Atributos de traza (`record_trace_attributes`, RNF-004)

| Atributo | Valor |
|---|---|
| `agent.name` | `"langgraph_triage_agent"` |
| `agent.strategy` | `"heuristic_fallback"` si `floor.overridden`, si no `"langgraph_agent"` |
| `guardrail.injection_detected` | `injection_detected` |
| `guardrail.flags` | `report_assessment.matched_patterns + rag_flags + floor.override_flags` |
| `guardrail.retrieved_ids` | `[m.incident_id for m in similar]` |
| `triage.severity` | `floor.severity` |

El camino de fallo (`fallback_rule_based`, agente no disponible/timeout/salida inválida) no cambia:
sigue sin guardrails porque no interpola nada en un prompt de LLM en ese nodo.

## `TriageRequestSchema` (adaptador de entrada REST, `api/schemas.py`) — extendido

| Campo | Antes | Después |
|---|---|---|
| `incident_id` | `str` | `str = Field(max_length=64)` (endurecimiento adicional de forma, más allá de lo que pedía FR-009 literalmente) |
| `raw_text` | `str` | `str = Field(max_length=4000)` (FR-009, Clarifications Q3) |

Validación de longitud ocurre en el esquema Pydantic (forma de la solicitud HTTP), antes de que
`IncidentService.triage_incident` valide vacíos/espacios (Principio II: la validación de forma de
negocio sigue solo en `IncidentService`; el límite de longitud es forma de *transporte* HTTP, igual
que ya lo es la serialización JSON del propio esquema).

> Nota de alcance (implementación): el pedido original también incluía un límite de 200
> caracteres para un campo `title`. `TriageRequestSchema` no tiene ese campo (el único `title`
> de `api/schemas.py` es de **salida**, en `ActiveIncidentItemSchema`, reflejando datos ya
> persistidos). Aplicar `max_length` ahí habría arriesgado una validación fallida (500) al servir
> un incidente ya existente cuyo título excediera el límite, en vez de rechazar una entrada nueva;
> se dejó sin aplicar y se documenta aquí como decisión explícita, no como omisión.

## Autenticación por API key (adaptador de entrada REST, `api/app.py` + `factory.py`) — nuevo

| Pieza | Ubicación | Contrato |
|---|---|---|
| Lector de configuración | `factory.py` (mismo patrón que `is_mcp_readonly_enabled`) | `get_configured_api_key() -> Optional[str]`: lee `INCIDENTOPS_API_KEY`; `None` si no está configurada o está vacía. |
| Dependencia FastAPI | `api/app.py` | `_verify_optional_api_key(x_api_key: Optional[str] = Header(None))`: si `get_configured_api_key()` es `None`, no hace nada (deja pasar); si no, compara con `hmac.compare_digest`; sin coincidencia o sin encabezado → `HTTPException(401)`. |
| Rutas protegidas | `api/app.py` | `POST /api/v1/incidents/triage`, `GET /api/v1/incidents/summary` → `dependencies=[Depends(_verify_optional_api_key)]`. |
| Ruta exenta | `api/app.py` | `GET /health` → sin la dependencia, en cualquier configuración (FR-008). |
| Forma del cuerpo 401 | `api/app.py` | `@app.exception_handler(HTTPException) handle_http_exception`: reescribe `{"detail": ...}` (por defecto de FastAPI) a `{"error": ...}`, igual que el 422/500 de este adaptador. |

## Manejador de errores no controlados (adaptador de entrada REST, `api/app.py`) — extendido

| Antes | Después |
|---|---|
| `JSONResponse(status_code=500, content={"error": str(exc)})` | `print(f"...: {exc}", file=sys.stderr)` (detalle solo en el proceso) + `JSONResponse(status_code=500, content={"error": "Error interno inesperado al procesar la solicitud."})` (cuerpo fijo, FR-010/RNF-002) |

## `Dockerfile` — extendido (FR-011)

| Antes | Después |
|---|---|
| Sin `USER`; el proceso corre como `root` (por defecto de `python:3.12-slim`) | Se crea un usuario de sistema sin privilegios (`appuser`), se ajusta la propiedad de `/app` y se declara `USER appuser` antes del `CMD`. Los pasos `uv sync`/`COPY` siguen corriendo como `root` durante el build (Decisión 8). |

## `.github/workflows/ci.yml` — extendido (FR-012)

| Antes | Después |
|---|---|
| Un paso `uv run ruff check src/ evals/ tests/` (fronteras hexagonales, `select` de `pyproject.toml`) | + un paso nuevo e independiente `uv run ruff check --select S src/` (análisis estático de seguridad, alcance solo `src/`), sin modificar el paso existente ni `pyproject.toml`. |

## Trazabilidad escenario → artefacto

| Escenario BDD | Pieza de este modelo de datos |
|---|---|
| 1 | `report_assessment` + envoltura `<untrusted_incident_report>` |
| 2 | `enforce_triage_security_floor` + `TriageSecurityFloorDecision` |
| 3 | `sanitize_similar_matches` + envoltura `<untrusted_similar_incident>` (ya existente, reutilizada) |
| 4 | `enforce_triage_security_floor` con `injection_detected=False` para el candidato limpio (no interviene) |
| 5, 6 | Autenticación por API key |
| 7 | `TriageRequestSchema.raw_text` con `max_length=4000` |
| 8 | Manejador de errores no controlados + exención de `/health` |
| 9 | `Dockerfile` (`USER appuser`) + paso de CI `ruff check --select S` |
