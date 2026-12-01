# Tareas: Agente de triaje con recuperación semántica y fallback determinista

**Entrada**: `specs/005-langgraph-triage-agent/` (plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md)

**Pruebas**: incluidas (Constitución V y VI; plan: `tests/test_spec_005_triage_agent.py`, 100 % offline, funciones `test_bdd_*` 1:1 con los escenarios de la spec).

**Formato**: `- [ ] T### [P?] [US?] Descripción con ruta`. `[P]` = paralelizable (archivos distintos, sin dependencias pendientes).

Ejecutar todo desde `week-1/starter-project`. Antes de cerrar cada fase: `uv run pytest -v` y `uv run ruff check src/`.

## Fase 1: Preparación

- [X] T001 Ejecutar `uv sync`, `uv run pytest -v` y `uv run ruff check src/` y anotar la línea base verde (sin cambios de código) para detectar regresiones.
- [X] T002 [P] Crear `tests/test_spec_005_triage_agent.py` con el docstring de módulo y los dobles reutilizables: `FakeSemanticSearch` (implementa `IncidentSemanticSearchPort`, devuelve `SimilarIncidentMatch` configurables, puede lanzar excepción, registra llamadas) y `FakeStructuredLLM` (expone `with_structured_output(schema)` y `invoke(prompt)`; modos: respuesta válida, excepción, `TimeoutError`, literal inválido); sin red ni claves (research.md §8).

- [X] T033 Aislar las pruebas del entorno (hallazgo C1): añadir en `tests/conftest.py` una fixture `autouse` que haga `monkeypatch.delenv("GEMINI_API_KEY", raising=False)` y `monkeypatch.delenv("GEMINI_MODEL", raising=False)`, de modo que `create_incident_service(...)` en `tests/test_mcp_server.py` y `tests/test_week3_mcp_and_dedup_agent.py` nunca construya el agente real; las pruebas de T016/T029 que necesiten clave la fijan explícitamente en su propio alcance. Sin modificar esos archivos de prueba existentes. (Se numera T033 por añadirse tras el análisis; ejecutar tras T002.)

## Fase 2: Fundacional (bloquea las historias)

- [X] T003 Extender `TriageResult` en `src/domain/models.py` con `strategy: str = "heuristic"` y `similar_incident_ids: tuple[str, ...] = ()` al final de la dataclass, según `data-model.md` → `TriageResult.strategy` y `TriageResult.similar_incident_ids`; sin imports nuevos ni lectura de reloj.
- [X] T004 Añadir `TriageClassifierPort` (`typing.Protocol`, `@runtime_checkable`, `classify(incident_id: str, raw_text: str) -> TriageResult`) en `src/application/ports.py`, importando `TriageResult` del dominio.
- [X] T005 Extender `IncidentService.__init__` en `src/application/services.py` con `triage_classifier: Optional[TriageClassifierPort] = None`; en `triage_incident`, tras la validación existente, delegar en el clasificador si existe y, si es `None`, en `classify_incident_report` como hasta ahora. `create_incident` sigue usando `triage_incident`.
- [X] T006 Añadir en `IncidentService.triage_incident` (`src/application/services.py`) la red de seguridad (research.md §1): ante cualquier excepción del clasificador, o `severity`/`recommended_team` fuera de `get_args(SeverityLevel)`/`get_args(TeamName)`, usar `classify_incident_report` y `dataclasses.replace(..., strategy="heuristic_fallback")`, conservando `similar_incident_ids` si el resultado original los traía; sin reglas de severidad nuevas.
- [X] T007 [P] Prueba de regresión de compatibilidad en `tests/test_spec_005_triage_agent.py`: `test_bdd_compatibilidad_hacia_atras` (Escenario 9) — un `TriageResult` construido sin los campos nuevos tiene `strategy == "heuristic"` y `similar_incident_ids == ()`, y `IncidentService(repo).triage_incident(...)` devuelve los campos previos sin cambios.

**Punto de control**: `uv run pytest -v` y `uv run ruff check src/` en verde; la suite previa sin modificar.

## Fase 3: Historia 1 — Triaje enriquecido con el historial (P1)

**Meta**: el agente clasifica con apoyo de incidentes similares y expone `strategy="langgraph_agent"` y `similar_incident_ids`.

**Prueba independiente**: con `FakeSemanticSearch` y `FakeStructuredLLM` válido, el reporte parafraseado devuelve P0 / `payments-gateway` / Backend-Core / `langgraph_agent` con los IDs similares.

### Pruebas (escribir primero, deben fallar)

- [X] T008 [P] [US1] `test_bdd_reporte_parafraseado_clasificado_con_historial` (Escenario 1) en `tests/test_spec_005_triage_agent.py`: texto "caída total de cobros en checkout" sin "502" ni "urgente"; espera `severity` P0, `component` `payments-gateway`, `recommended_team` Backend-Core, `strategy` `langgraph_agent`, `similar_incident_ids` con el ID del similar.
- [X] T009 [P] [US1] `test_bdd_historial_incluye_abiertos_y_resueltos` (Escenario 2) en el mismo archivo: dos similares (uno `OPEN`, uno `RESOLVED`); verificar que la búsqueda se llamó con `only_open=False`, `limit=3`, `min_similarity=0.45` y `exclude_incident_id` igual al `incident_id`; máx. 3 IDs.
- [X] T010 [P] [US1] `test_bdd_triaje_continua_sin_incidentes_similares` (Escenario 3, bloque 3a) en el mismo archivo: búsqueda vacía → 200, `strategy` `langgraph_agent` y `similar_incident_ids` vacía.
- [X] T034 [P] [US1] `test_bdd_triaje_continua_con_busqueda_caida` (Escenario 3, bloque 3b) en el mismo archivo: búsqueda que lanza excepción → clasifica igual, campos de triaje presentes y `similar_incident_ids` vacía, sin abortar. (Separada de T010 por la regla de una función por bloque gherkin; numerada T034 tras el análisis.)

### Implementación

- [X] T011 [US1] Crear `src/adapters/outbound/langgraph_triage_agent.py` con `RuleBasedTriageClassifier(strategy: str = "heuristic")` que implementa `TriageClassifierPort` devolviendo `dataclasses.replace(classify_incident_report(...), strategy=strategy)` (data-model.md → "Clasificadores").
- [X] T012 [US1] En el mismo archivo, definir el estado del grafo (`TypedDict`) y el esquema de salida estructurada `_TriageOutput` (Pydantic, solo en el adaptador) con `severity`, `component`, `recommended_team`, `duplicate_group_key`, `rationale`; severidad y equipo como `Literal` según `data-model.md` → `TriageResult.severity` y `TriageResult.recommended_team`.
- [X] T013 [US1] Implementar el nodo `retrieve_similar_incidents` en `LangGraphTriageAgent`: llama a `IncidentSemanticSearchPort.search_similar(raw_text, limit=3, only_open=False, exclude_incident_id=incident_id, min_similarity=0.45)`; si no hay puerto, vacío o excepción, continúa con `similar=[]` sin abortar.
- [X] T014 [US1] Implementar el nodo `reason_triage`: `_get_llm()` perezoso (`llm` inyectado o `ChatGoogleGenerativeAI` con `GEMINI_API_KEY`, `GEMINI_MODEL` por defecto `gemini-2.5-flash`, `TRIAGE_LLM_TIMEOUT_SECONDS` por defecto 10, `max_retries=0`, `temperature=0`), prompt con criterios P0–P3, componentes y los cuatro equipos válidos, y los similares como referencia; `.with_structured_output(_TriageOutput)`. Construir `TriageResult` con `strategy="langgraph_agent"` y `similar_incident_ids` limitado a 3, tomando `symptom_category`, `impact_scope` y `consistency_ratio` del motor de reglas (Principio I).
- [X] T015 [US1] Construir el `StateGraph` (`START → retrieve_similar_incidents → reason_triage → END`, con arista condicional a `fallback_rule_based` ante `error`) y exponer `LangGraphTriageAgent.classify(incident_id, raw_text)`; el nodo `fallback_rule_based` usa el `RuleBasedTriageClassifier` inyectado y conserva `similar_incident_ids` (clarificación 2).

**Punto de control**: T008–T010 pasan sin red.

## Fase 4: Historia 2 — El triaje nunca se queda sin respuesta (P1)

**Meta**: sin clave, con error/timeout o con salida inválida, el resultado es válido con `strategy="heuristic_fallback"`.

**Prueba independiente**: cada modo de `FakeStructuredLLM` (y la ausencia de clave) devuelve 200/triaje válido y `heuristic_fallback`.

### Pruebas

- [X] T016 [P] [US2] `test_bdd_sin_credencial_usa_respaldo_determinista` (Escenario 4) en `tests/test_spec_005_triage_agent.py`: agente sin `llm` y sin `GEMINI_API_KEY` (monkeypatch del entorno); `strategy` `heuristic_fallback` y campos iguales a `classify_incident_report`.
- [X] T017 [P] [US2] `test_bdd_error_o_timeout_del_proveedor_activa_respaldo` (Escenario 5): LLM que lanza excepción y variante `TimeoutError`; `heuristic_fallback` y `similar_incident_ids` conserva los IDs recuperados (máx. 3).
- [X] T018 [P] [US2] `test_bdd_salida_fuera_de_literales_activa_respaldo` (Escenario 6): LLM con `severity="P9"` y variante con equipo inexistente; `heuristic_fallback` y valores válidos.
- [X] T019 [P] [US2] `test_red_de_seguridad_del_servicio_ante_clasificador_defectuoso` (prueba de soporte, no BDD: no corresponde a un escenario de la spec): doble de `TriageClassifierPort` que lanza excepción inyectado en `IncidentService`; el servicio devuelve `heuristic_fallback` (cubre T006).

### Implementación

- [X] T020 [US2] En `reason_triage` (`src/adapters/outbound/langgraph_triage_agent.py`) registrar `error` y no llamar a red cuando falta `GEMINI_API_KEY`; capturar excepciones y `TimeoutError` del proveedor.
- [X] T021 [US2] Añadir la validación de salida del agente según `data-model.md` → `TriageResult.severity`, `TriageResult.recommended_team` y `TriageResult.duplicate_group_key` (`get_args(SeverityLevel)`, `get_args(TeamName)` y formato de clave); cualquier desvío establece `error` y la arista condicional enruta a `fallback_rule_based`.

**Punto de control**: T016–T019 pasan; la red de seguridad de T006 también.

## Fase 5: Historia 3 — Mismo contrato en REST, CLI y MCP (P2)

**Meta**: los tres canales exponen `strategy` y `similar_incident_ids`, rechazan entradas vacías antes del agente, y los contratos previos no cambian.

**Prueba independiente**: el mismo reporte e historial por REST, CLI y MCP devuelve los mismos valores.

### Pruebas

- [X] T022 [P] [US3] `test_bdd_entradas_vacias_rechazadas_api` / `_cli` / `_mcp` (Escenario 7, tres funciones, una por bloque gherkin) en `tests/test_spec_005_triage_agent.py`: `incident_id` o `raw_text` vacío o solo espacios → 422, salida 1 con `{"error"}` en stderr, `{"error","code":400}`; verificar que `FakeSemanticSearch` y `FakeStructuredLLM` no recibieron llamadas.
- [X] T023 [P] [US3] `test_bdd_paridad_rest_cli_mcp_campos_nuevos` (Escenario 8): `POST /api/v1/incidents/triage` con `api_client`, comando `triage` con `cli_runner` + `cli_app_under_test`, y `triage_incident` y `create_incident` vía `server.tool_functions` de `build_server`; mismos `strategy` y `similar_incident_ids` (lista JSON) y `create_incident` incluye `triage_strategy`; cada prueba con su propio `SQLiteIncidentRepository` en memoria.

### Implementación

- [X] T024 [P] [US3] Añadir `strategy: str = "heuristic"` y `similar_incident_ids: list[str] = []` a `TriageResponseSchema` en `src/adapters/inbound/api/schemas.py`; confirmar en `src/adapters/inbound/api/app.py` que `TriageResponseSchema(**asdict(result))` convierte la tupla en lista (ajustar solo si hace falta).
- [X] T025 [P] [US3] Hacer que el JSON de `src/adapters/inbound/cli.py` (`triage`) incluya ambos campos con `similar_incident_ids` como lista (`asdict` + conversión de tupla); sin lógica de negocio.
- [X] T026 [US3] En `src/adapters/inbound/mcp_server.py`: convertir `similar_incident_ids` a lista en `triage_incident` y `create_incident`, y añadir `triage_strategy` en la raíz de la respuesta de `create_incident`; diagnósticos solo a `stderr` (ADR-005).
- [X] T027 [US3] Actualizar los docstrings de `triage_incident` y `create_incident` en `src/adapters/inbound/mcp_server.py` para documentar `strategy` (`heuristic`, `langgraph_agent`, `heuristic_fallback`), `similar_incident_ids` (historial abierto y resuelto, máx. 3, similitud ≥ 0.45), el rol de la memoria semántica y el fallback determinista ante errores; quitar la frase "motor de triaje determinista" que ya no describe el comportamiento.
- [X] T028 [US3] Cablear `create_incident_service()` en `src/adapters/outbound/factory.py`: sin `GEMINI_API_KEY` → `RuleBasedTriageClassifier("heuristic_fallback")`; con clave → `LangGraphTriageAgent` con `RuleBasedTriageClassifier("heuristic_fallback")` como respaldo y `PgVectorIncidentSemanticStore` solo si `DATABASE_URL` es `postgresql://` (import perezoso; si no, `None`); inyectar con `IncidentService(repository, triage_classifier=...)`.
- [X] T029 [P] [US3] Prueba de soporte `test_fabrica_sin_clave_usa_respaldo` (no BDD: no corresponde a un escenario de la spec) en `tests/test_spec_005_triage_agent.py`: con `GEMINI_API_KEY` ausente, `create_incident_service("sqlite:///:memory:")` devuelve triaje con `heuristic_fallback`; con una clave ficticia y sin red no se invoca el proveedor real (monkeypatch de `_get_llm`/inyección).

**Punto de control**: paridad verde en los tres canales.

## Fase 6: Cierre y transversales

- [X] T030 Ejecutar `uv run pytest -v` completo (suites de H001–H004, MCP y Semana 3 sin modificaciones) y `uv run ruff check src/` sin TID251/TID252; corregir cualquier regresión.
- [X] T031 [P] Actualizar `AGENTS.md` (layout: puerto `TriageClassifierPort`, `langgraph_triage_agent.py`, campos nuevos, variable `TRIAGE_LLM_TIMEOUT_SECONDS`, comando `pytest tests/test_spec_005_triage_agent.py`) y, de forma obligatoria (hallazgo C4), en `docs/adr/006-agente-triaje-langgraph-con-fallback.md`: corregir la ubicación de `RuleBasedTriageClassifier` (adaptador de salida en `src/adapters/outbound/langgraph_triage_agent.py`, no en el dominio; el dominio conserva `classify_incident_report`, plan D3), reflejar el respaldo en dos capas (plan D1), actualizar el diagrama Mermaid en consecuencia y cambiar **Estado** a "Aceptado" una vez que `uv run pytest -v` y `uv run ruff check src/` pasen; no tocar `CONTEXT_LOG.md`.
- [X] T032 Recorrer `specs/005-langgraph-triage-agent/quickstart.md` (pasos 1–4) y confirmar los resultados esperados.

## Dependencias y orden

- Fase 1 → Fase 2 (bloquea todo) → Fases 3 y 4 (ambas P1; la 4 reutiliza el módulo de la 3, así que T020–T021 van después de T015) → Fase 5 → Fase 6.
- Dentro de cada historia: pruebas (deben fallar) → implementación.
- T003 → T004 → T005 → T006 (mismos archivos de aplicación/dominio, secuenciales).
- T011 → T012 → T013 → T014 → T015 (mismo archivo, secuenciales).
- T024, T025 son paralelas entre sí; T026 y T027 comparten archivo.
- T028 depende de T011–T015 y T005.

## Ejemplo de paralelismo

```text
Tras la Fase 2:  T008, T009, T010 (pruebas US1, mismo archivo: escribir en un mismo bloque, ejecutables en paralelo)
Fase 5:          T024 (schemas.py) ‖ T025 (cli.py) ‖ T022/T023 (pruebas)
```

## Estrategia de implementación

1. **MVP (Historias 1 + 2, P1)**: Fases 1–4. Entrega el agente con fallback; ya es verificable offline por servicio.
2. **Incremento**: Fase 5 expone el contrato en los tres canales y cablea la fábrica.
3. **Cierre**: Fase 6.

## Resumen

- Total: 34 tareas. Fase 1: 3 (T001, T002, T033) · Fase 2: 5 · US1: 9 (incl. T034) · US2: 6 · US3: 8 · Cierre: 3.
- Mapeo de escenarios de la spec: 1→T008, 2→T009, 3→T010 (3a) y T034 (3b), 4→T016, 5→T017, 6→T018, 7→T022, 8→T023, 9→T007.
