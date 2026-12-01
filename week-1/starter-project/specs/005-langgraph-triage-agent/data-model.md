# Modelo de datos (Phase 1): Agente de triaje

## `TriageResult` (dominio, `src/domain/models.py`) — extendido

Dataclass `frozen=True`. Se añaden dos campos **al final**, con valores por defecto.

| Campo | Tipo | Defecto | Regla |
|-------|------|---------|-------|
| `incident_id` … `consistency_ratio` | sin cambios | sin cambios | — |
| `strategy` | `str` | `"heuristic"` | Valores: `"heuristic"`, `"langgraph_agent"`, `"heuristic_fallback"`. |
| `similar_incident_ids` | `tuple[str, ...]` | `()` | Máx. 3; excluye el propio `incident_id`; en JSON es lista. |

### Valores válidos y formato (restricciones canónicas)

| Campo | Restricción |
|-------|-------------|
| `TriageResult.severity` | `SeverityLevel`: `P0`, `P1`, `P2`, `P3`. |
| `TriageResult.recommended_team` | `TeamName`: `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM`. |
| `TriageResult.duplicate_group_key` | Formato `<component>:<symptom_category>`; ambas partes no vacías. |
| `TriageResult.strategy` | Solo `heuristic`, `langgraph_agent` o `heuristic_fallback`. |
| `TriageResult.similar_incident_ids` | Máx. 3; sin el `incident_id` del propio reporte; sin duplicados. |

Estas restricciones no se redefinen en el dominio: son las ya vigentes de `SeverityLevel`,
`TeamName` y H001; aquí quedan citables para las tareas T006, T012 y T021.

Invariantes: sin I/O ni reloj; ningún import de SDKs de IA. `classify_incident_report` no cambia
y devuelve los defaults.

## `TriageClassifierPort` (aplicación, `src/application/ports.py`) — nuevo

`typing.Protocol`, `@runtime_checkable`:

```text
classify(incident_id: str, raw_text: str) -> TriageResult
```

Contrato: recibe entradas ya validadas; puede lanzar excepciones (el servicio las contiene).

## `IncidentService` (aplicación) — extendido

- `__init__(repository, triage_classifier: Optional[TriageClassifierPort] = None)`.
- `triage_incident(...)`: valida (única validación de forma) → `classifier.classify` si existe, si no `classify_incident_report` → red de seguridad: ante excepción o literales inválidos (`severity` ∉ `SeverityLevel`, `recommended_team` ∉ `TeamName`) usa `classify_incident_report` y `dataclasses.replace(result, strategy="heuristic_fallback")`.
- `create_incident(...)`: sin cambios; ya usa `triage_incident`.

## Clasificadores (adaptador de salida, `langgraph_triage_agent.py`) — nuevos

| Clase | Constructor | Comportamiento |
|-------|-------------|----------------|
| `RuleBasedTriageClassifier` | `strategy: str = "heuristic"` | `replace(classify_incident_report(...), strategy=strategy)` |
| `LangGraphTriageAgent` | `semantic_search: Optional[IncidentSemanticSearchPort]`, `fallback: RuleBasedTriageClassifier`, `llm: Optional[Any] = None` | Grafo de 3 nodos; ver abajo |

### Estado del grafo (`TypedDict`)

| Clave | Tipo | Origen |
|-------|------|--------|
| `incident_id`, `raw_text` | `str` | entrada |
| `similar` | `list[SimilarIncidentMatch]` | `retrieve_similar_incidents` |
| `error` | `Optional[str]` | `reason_triage` si hay fallo |
| `result` | `Optional[TriageResult]` | `reason_triage` o `fallback_rule_based` |

### Transiciones

```text
START → retrieve_similar_incidents → reason_triage ─(ok)──────────────→ END
                                         └─(error)→ fallback_rule_based → END
```

`error` se establece por: clave ausente, excepción/timeout del proveedor, `severity` o
`recommended_team` fuera de literal, clave de duplicado mal formada.

### Tabla de resultados

| Situación | `strategy` | `similar_incident_ids` |
|-----------|------------|------------------------|
| Agente OK | `langgraph_agent` | IDs recuperados (≤3) |
| Agente OK, búsqueda vacía o caída | `langgraph_agent` | `()` |
| Fallo del agente con búsqueda previa OK | `heuristic_fallback` | IDs recuperados (≤3) |
| Sin clave (fábrica) | `heuristic_fallback` | `()` |
| Sin clasificador inyectado | `heuristic` | `()` |

## Esquemas de entrada/salida (adaptadores)

`TriageResponseSchema` (REST): + `strategy: str = "heuristic"`, + `similar_incident_ids: list[str] = []`.
CLI y MCP serializan `asdict(TriageResult)` (tupla → lista JSON). MCP `create_incident`: raíz con
`incident`, `triage` (incluye ambos campos) y `triage_strategy`.
