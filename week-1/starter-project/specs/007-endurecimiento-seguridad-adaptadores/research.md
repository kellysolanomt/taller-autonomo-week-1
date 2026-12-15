# Investigación (Fase 0): Endurecimiento de seguridad en adaptadores y quality gates

No quedan `NEEDS CLARIFICATION` del Technical Context: el alcance de negocio ya se resolvió en
`/speckit-clarify` (ver `spec.md` § Clarifications). Las decisiones de abajo son técnicas —
**cómo** implementar lo que la spec ya fijó— y se apoyan en patrones ya existentes en el código,
no en alternativas de stack nuevas.

## Decisión 1 — El guardrail de prompts se extiende en `agent_guardrails.py`, sin módulo nuevo

**Decisión**: `LangGraphTriageAgent` reutiliza directamente `inspect_and_sanitize_text` y
`sanitize_similar_matches`, ya existentes en `src/adapters/outbound/agent_guardrails.py`, para
FR-001/FR-002. No se crea un módulo de guardrails separado para el agente de triaje.

**Rationale**: es exactamente lo que ADR-008/Principio VIII exige ("reutilizando un mecanismo de
guardrails compartido... en vez de que cada agente implemente su propia variante"). El agente de
deduplicación (`langgraph_duplicate_detector.py`) ya consume estas mismas funciones para el mismo
problema (inyección directa + RAG poisoning); es el precedente directo a replicar.

**Alternativas consideradas**: crear `triage_guardrails.py` dedicado — rechazada: duplicaría la
lista de patrones de inyección y el escapado XML, con el riesgo de que ambos módulos diverjan con
el tiempo (exactamente lo que ADR-008 quiso evitar).

## Decisión 2 — Envolver `raw_text` con `wrap_untrusted_xml`

**Decisión (ajustada en implementación)**: el reporte nuevo se envuelve con
`wrap_untrusted_xml("untrusted_incident_report", report_assessment.sanitized_text)`, no con un
f-string estático. Los incidentes similares siguen envolviéndose vía `sanitize_similar_matches`
(que internamente usa `wrap_untrusted_xml`), sin cambios.

**Rationale**: instrucción explícita del usuario al implementar ("reutilizar ... `wrap_untrusted_xml`
..."); usar la función de escapado también para el reporte nuevo deja a `LangGraphTriageAgent` más
consistente internamente (un único mecanismo de envoltura XML para las dos fuentes no confiables)
que replicar el f-string plano que `langgraph_duplicate_detector.py` usa para `title`/`raw_text` —
una pequeña mejora de robustez sobre ese precedente, no una regresión respecto a él.

**Alternativas consideradas**: f-string plano, igual que `langgraph_duplicate_detector.py` (decisión
original de este documento) — descartada al implementar: `wrap_untrusted_xml` ya existe, no cuesta
nada adicional usarla aquí, y evita cualquier duda futura sobre si el texto saneado podría, en un
caso límite no cubierto por `inspect_and_sanitize_text`, seguir conteniendo un carácter `<`/`>`
problemático.

## Decisión 3 — `enforce_triage_security_floor` vive junto a `enforce_dedup_security_guard`

**Decisión**: nueva función en `agent_guardrails.py`, con la firma:

```text
enforce_triage_security_floor(
    heuristic_severity, heuristic_team,
    llm_severity, llm_team,
    injection_detected: bool,
) -> TriageSecurityFloorDecision
```

`injection_detected` lo calcula el llamador (`reason_triage`) como el OR de
`report_assessment.injection_detected` y "algún `rag_flags` termina en `:injection`" — el mismo OR
que `langgraph_duplicate_detector.py` ya calcula para sus propias trazas.

**Rationale**: misma forma que `enforce_dedup_security_guard` (mismo archivo, mismo estilo de
`dataclass` de decisión + `override_flags`), lo que mantiene la revisión de código simple y
consistente. Pasar un booleano ya resuelto (en vez de las listas crudas) es suficiente porque el
piso de triaje no necesita filtrar IDs como sí hace la guardia de duplicados — solo decide si
acepta o descarta la propuesta del LLM.

**Alternativas consideradas**: que la función reciba `report_matched_patterns`/`rag_flags` crudos,
igual que `enforce_dedup_security_guard` — rechazada: añadiría parámetros y lógica de OR dentro de
la función sin necesidad, ya que el llamador los tiene disponibles y ya calcula ese OR para las
trazas de todos modos.

## Decisión 4 — Condición de activación: `heuristic_severity == "P0"`, no `symptom_category`

**Decisión**: el piso se activa solo cuando `heuristic_severity == "P0"` **y**
`injection_detected` **y** (`llm_severity != heuristic_severity` **o**
`llm_team != heuristic_team`).

**Rationale**: coincide exactamente con los dos invariantes de la spec (fuga IDOR → P0, caída
total 502 → P0) y con el Caso Límite 1 ("clasificación heurística real es de baja severidad ⇒ el
piso no interviene"). Comparar por `severity` evita que el adaptador tenga que conocer o replicar
la tabla de precedencia de síntomas del dominio (`data_exposure > outage > ...`); esa tabla vive
solo en `src/domain/triage_rules.py` (Principio I) y el adaptador no debe reimplementarla ni
siquiera parcialmente.

**Alternativas consideradas**: condicionar por `symptom_category in {"data_exposure", "outage"}` —
rechazada: un `outage` de alcance `individual`/`staging` no es P0 (tope en P2, Constitución §
Restricciones de Dominio), así que filtrar por síntoma sin su alcance reintroduciría exactamente la
regla de negocio que el adaptador no debe conocer; filtrar por `severity` ya resuelto por el
dominio es la frontera correcta.

## Decisión 5 — Reutilizar el literal `strategy="heuristic_fallback"` cuando el piso interviene

**Decisión**: cuando el piso descarta la propuesta del LLM, la respuesta usa
`strategy=STRATEGY_FALLBACK` (`"heuristic_fallback"`, ya existente), no un literal nuevo.

**Rationale**: `TriageResult.strategy` ya es exactamente la señal que la spec pide ("`strategy`
refleja que intervino el respaldo determinista", Escenario 2) y `"heuristic_fallback"` ya significa
"el clasificador determinista resolvió esta respuesta". Añadir un cuarto literal exigiría tocar el
`Literal` de `src/domain/models.py` (ADR-006, spec 005), un cambio de contrato de dominio con mayor
radio de impacto (REST/CLI/MCP, specs 001/005/006) que no pide ningún FR/SC de este spec.

**Alternativas consideradas**: nuevo literal `"security_floor_override"` — rechazada por ahora: la
distinción fina entre "el agente falló/tardó" y "el piso de seguridad intervino" ya queda
disponible para auditoría en `guardrail.flags`/`guardrail.injection_detected` (Decisión 8), sin
necesidad de tocar el contrato de dominio; se puede revisar con su propio ADR si en el futuro un
consumidor necesita distinguirlo en el campo `strategy` mismo.

## Decisión 6 — Autenticación por API key como dependencia FastAPI, leída desde `factory.py`

**Decisión**: una dependencia de FastAPI (`Depends`) aplicada solo a
`POST /api/v1/incidents/triage` y `GET /api/v1/incidents/summary`, que compara el header
`X-API-Key` contra `INCIDENTOPS_API_KEY` con `hmac.compare_digest` (tiempo constante). El valor
configurado se lee mediante una función nueva en `factory.py` (p. ej. `get_configured_api_key()`),
siguiendo el mismo patrón ya usado por `is_mcp_readonly_enabled()`.

**Rationale**: mismo patrón ya establecido (lector de bandera/secreto de entorno en `factory.py`,
consumido por el adaptador de entrada correspondiente). `hmac.compare_digest` es la forma estándar
de la biblioteca estándar para comparar secretos sin fuga por temporización, sin dependencia nueva.
Una dependencia por ruta (no un middleware global) hace explícito que `GET /health` queda fuera sin
necesidad de mantener una lista de exclusiones dentro de un middleware.

**Alternativas consideradas**: middleware global sobre toda la app con una lista de rutas exceptuadas
— rechazada: complica cumplir FR-008 (`/health` siempre accesible) y dispersa la decisión de qué
rutas requieren credencial lejos de la propia definición de cada ruta.

## Decisión 7 — Manejador de errores: cuerpo fijo + detalle solo en el proceso

**Decisión**: el manejador de excepciones no controladas devuelve siempre
`{"error": "internal_server_error"}` con 500; el mensaje real de la excepción se imprime solo a
`stderr` del proceso (nunca al cuerpo de la respuesta HTTP).

**Rationale**: cumple FR-010/RNF-002 sin perder observabilidad operativa (el detalle sigue en los
logs del contenedor, inspeccionables por quien opera el servicio). Es el mismo patrón ya usado por
el servidor MCP (diagnósticos solo a `stderr`, nunca en la respuesta al llamador).

**Alternativas consideradas**: añadir un ID de correlación único por error en la respuesta — fuera
de alcance (ningún FR/SC de este spec lo pide); queda como posible trabajo futuro, no bloquea este
hito.

## Decisión 8 — `Dockerfile`: usuario no root solo al final, build sin cambios

**Decisión**: se agrega la creación de un usuario sin privilegios (`appuser`) y un `USER appuser`
justo antes del `CMD`, con `chown` del directorio `/app` ya construido. Los pasos de `uv sync` y
`COPY` existentes no cambian de usuario.

**Rationale**: `uv sync`/la caché de `uv` escriben en rutas que asumen `root` (el usuario por
defecto de `python:3.12-slim`); cambiar de usuario solo para el proceso en ejecución evita resolver
`HOME`/permisos de caché de `uv` para un usuario no root durante el build, que es complejidad
innecesaria para lo que pide FR-011 (el proceso en ejecución, no el build, es la superficie de
ataque relevante si el contenedor se ve comprometido en runtime).

**Alternativas consideradas**: ejecutar todo el build como `appuser` desde el inicio — rechazada
por la razón anterior; no aporta nada que FR-011/Escenario 9 pidan.

## Decisión 9 — `ruff check --select S` como paso de CI nuevo, sin tocar `pyproject.toml`

**Decisión**: se agrega un paso nuevo `uv run ruff check --select S src/` en
`.github/workflows/ci.yml` (raíz del repo). No se modifica `[tool.ruff.lint] select` en
`pyproject.toml`.

**Rationale**: `--select` en la línea de comandos sobreescribe el `select` configurado por
defecto (`E4,E7,E9,F,TID`) solo para esa invocación; el paso ya existente de fronteras hexagonales
(`ruff check src/ evals/ tests/`) queda intacto. Dos compuertas independientes (una por fronteras,
otra por seguridad) hacen explícito cuál falló, tal como pide FR-012, sin arriesgar que agregar `S`
al `select` por defecto rompa silenciosamente otro comando que no lo espera.

**Alternativas consideradas**: agregar `"S"` al `select` por defecto de `pyproject.toml` —
rechazada: mezclaría ambas compuertas en el mismo comando (`ruff check src/ evals/ tests/`),
dificultando saber cuál de las dos falló, y correría `S` también sobre `evals/`/`tests/`, que
FR-012 no pide.

## Decisión 10 — Auditabilidad (RNF-004) reutilizando `observability.record_trace_attributes`

**Decisión**: `reason_triage` llama a `record_trace_attributes` con, como mínimo,
`agent.name`, `agent.strategy`, `guardrail.injection_detected`, `guardrail.flags`,
`guardrail.retrieved_ids` y `triage.severity` (implementación final: se mantiene exactamente esta
lista; `recommended_team` queda disponible para auditoría a través de `guardrail.flags` —
`floor:override_applied:...`— y del propio `TriageResult` final, sin necesidad de un atributo de
traza adicional), el mismo patrón que `langgraph_duplicate_detector.py` ya usa para V2.

**Rationale**: `record_trace_attributes` ya existe para esto (best-effort, nunca lanza, no-op si
`MLFLOW_TRACING_ENABLED=false`); reutilizarlo cumple "infraestructura de observabilidad ya
existente" (RNF-004/Supuestos) sin crear un canal de logging nuevo ni tocar dominio/aplicación.

**Nota de alcance de RNF-004**: igual que para V2 (deduplicación), el registro es *best-effort y
opt-in* — solo se persiste si `MLFLOW_TRACING_ENABLED=true`. RNF-004 exige que el hallazgo "quede
registrado de forma auditable" usando la infraestructura de observabilidad **existente**, y esa
infraestructura ya es opt-in por diseño del proyecto (mismo criterio que V2); este plan no cambia
ese valor por defecto ni introduce persistencia obligatoria nueva. Si el proyecto necesita
auditoría *siempre activa* (no opt-in), es una decisión distinta que requeriría su propio ADR.

**Alternativas consideradas**: `print`/log estructurado adicional a `stderr` — rechazada por
redundante mientras `record_trace_attributes` ya cubre el caso con el mismo patrón que V2; no hay
ningún FR/SC que pida un canal de auditoría independiente del ya existente.
