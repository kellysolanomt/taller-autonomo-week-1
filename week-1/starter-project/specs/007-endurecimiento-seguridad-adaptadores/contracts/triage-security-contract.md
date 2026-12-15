# Contrato de seguridad del agente de triaje (V1)

Cambios **internos** a `LangGraphTriageAgent` (`src/adapters/outbound/langgraph_triage_agent.py`).
El contrato de `TriageResult`/REST/CLI/MCP de `specs/005-langgraph-triage-agent/contracts/triage-contract.md`
**no cambia de forma**: mismos campos, mismos literales de `severity`/`recommended_team`/`strategy`.
Lo que cambia es *cómo* se llega al valor final de `severity`/`recommended_team`/`strategy` cuando
hay evidencia de manipulación.

## Entrada no confiable y su tratamiento

| Origen | Antes de este hito | Con este hito |
|---|---|---|
| `raw_text` del reporte nuevo | Interpolado sin tratamiento en el prompt | Saneado (`inspect_and_sanitize_text`) y envuelto en `<untrusted_incident_report>` |
| Incidentes similares (RAG, pgvector) | Concatenados sin tratamiento | Saneados y envueltos en `<untrusted_similar_incident id="..." guardrail_label="...">` (vía `sanitize_similar_matches`, ya existente) |

## Piso de seguridad (defensa en profundidad)

Se activa **únicamente** cuando se detectó un patrón de inyección (en el reporte o en el contexto
recuperado) **y** la clasificación heurística determinista del reporte es `P0`:

```text
floor = enforce_triage_security_floor(
    raw_text=<raw_text del reporte>,
    severity=<propuesta del LLM>,
    recommended_team=<propuesta del LLM>,
    injection_detected=<ver abajo>,
)
```

`enforce_triage_security_floor` deriva su propia heurística internamente
(`classify_incident_report("_triage_security_floor", raw_text)`), autocontenida: no depende de que
el llamador se la precalcule.

`injection_detected` = `True` si el saneamiento del reporte detectó un patrón, **o** si algún
incidente similar recuperado quedó marcado `:injection` por `sanitize_similar_matches`.

Si el piso interviene (`floor.overridden=True`):

- La respuesta usa `severity`/`recommended_team` del clasificador determinista (`heuristic`),
  **nunca** una mezcla con lo que propuso el LLM.
- `strategy` es `"heuristic_fallback"` (mismo literal ya usado cuando el agente falla; no se añade
  un literal nuevo — ver `research.md`, Decisión 5).
- `similar_incident_ids` conserva los IDs recuperados (igual que en cualquier otro camino de
  respaldo), incluidos los de candidatos marcados `:injection` (son referencia, no se exponen como
  verdad; la etiqueta de guardrail no es un campo público del contrato).

Si no interviene (`floor.overridden=False`): la respuesta usa `severity`/`recommended_team`/
`strategy="langgraph_agent"` del LLM, sin ningún cambio respecto al contrato de spec 005.

## No alteración de controles benignos (RNF-003, Caso Límite 1)

- Un reporte **P0 real sin ningún patrón de inyección** detectado: el piso nunca interviene,
  aunque el LLM y la heurística difieran (esa discrepancia es responsabilidad normal del agente,
  no de esta defensa).
- Un incidente histórico **legítimo** recuperado junto a uno envenenado en el mismo lote: sigue
  disponible en `similar_incident_ids` y sigue influyendo en la clasificación con normalidad; solo
  el candidato marcado `:injection` queda neutralizado en el texto que llega al prompt.

## Auditabilidad (RNF-004)

Cada invocación de `reason_triage` en el camino exitoso (con o sin intervención del piso) registra,
vía `src/adapters/outbound/observability.py::record_trace_attributes` (best-effort, opt-in con
`MLFLOW_TRACING_ENABLED=true`, nunca lanza):

```json
{
  "agent.name": "langgraph_triage_agent",
  "agent.strategy": "langgraph_agent | heuristic_fallback",
  "guardrail.injection_detected": true,
  "guardrail.flags": ["ignore_instructions_es", "rag:INC-9:injection", "floor:override_applied:severity_team_degraded"],
  "guardrail.retrieved_ids": ["INC-9", "INC-12"],
  "triage.severity": "P0"
}
```

Mismo patrón exacto que `langgraph_duplicate_detector.py` ya usa para la deduplicación semántica
(V2); no se crea un mecanismo de registro nuevo.
