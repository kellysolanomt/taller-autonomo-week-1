# Investigación (Phase 0): Agente de triaje LangGraph con fallback

No quedan `NEEDS CLARIFICATION`. Cada decisión sigue el formato Decisión / Justificación / Alternativas.

## 1. Orquestación del respaldo

- **Decisión**: dos capas. (a) Grafo con nodo `fallback_rule_based` alcanzado por aristas condicionales; (b) red de seguridad en `IncidentService.triage_incident`: `try classifier.classify(...) except Exception` más validación de literales, con respaldo a `classify_incident_report` y `strategy="heuristic_fallback"`.
- **Justificación**: la spec (FR-004) pide que el agente invoque el respaldo; la Constitución (VI) pide que la orquestación ocurra en un único punto de `IncidentService`. La capa (b) garantiza que ningún clasificador futuro deje al llamador sin respuesta.
- **Alternativas**: solo en el grafo (rechazada: otro clasificador de IA no tendría red); solo en el servicio (rechazada: contradice FR-004 y pierde el `rationale` del motivo del fallo).

## 2. Valores de `strategy`

- **Decisión**: `"heuristic"` (default de dominio / sin agente cableado), `"langgraph_agent"`, `"heuristic_fallback"` (agente intentado o configurado y no disponible). Ver clarificación 1.
- **Justificación**: distingue "nunca hubo agente" de "el agente falló".
- **Alternativas**: un único valor de respaldo (pierde diagnóstico).

## 3. Estructura del grafo

- **Decisión**: `StateGraph` con estado `TypedDict`: `START → retrieve_similar_incidents → reason_triage → END`, con arista condicional de `reason_triage` a `fallback_rule_based` cuando hay `error` (clave ausente, excepción, timeout, salida inválida). `retrieve_similar_incidents` nunca aborta: ante vacío o excepción continúa con `similar=[]`.
- **Justificación**: mismo patrón que `LangGraphDuplicateDetector` (nodos como métodos, aristas condicionales, `_get_llm()` perezoso).
- **Alternativas**: agente ReAct con herramientas (rechazada: no determinista y más difícil de probar offline).

## 4. Recuperación semántica

- **Decisión**: `search_similar(texto, limit=3, only_open=False, exclude_incident_id=incident_id, min_similarity=0.45)`. Los IDs devueltos viajan en `similar_incident_ids` (tupla, máx. 3), también en el respaldo (clarificación 2).
- **Justificación**: el puerto ya soporta estos parámetros; excluir el propio ID evita auto-referencias (clarificación 4).
- **Alternativas**: playbooks (fuera de alcance).

## 5. Salida estructurada y validación

- **Decisión**: `ChatGoogleGenerativeAI(...).with_structured_output(_TriageOutput)` donde `_TriageOutput` (Pydantic, **dentro del adaptador**) declara `severity: Literal["P0","P1","P2","P3"]`, `component: str`, `recommended_team: Literal[...cuatro equipos...]`, `duplicate_group_key: str`, `rationale: str`. Tras la invocación se revalida contra `get_args(SeverityLevel)` y `get_args(TeamName)`; el formato de la clave debe ser `<component>:<symptom_category>`. Cualquier desvío → fallback.
- **Justificación**: Pydantic está permitido en adaptadores, no en dominio. Los campos `symptom_category`, `impact_scope` y `consistency_ratio` se toman del motor de reglas para no reimplementar criterios (Principio I).
- **Alternativas**: parsear JSON libre (frágil).

## 6. Tiempo de espera y configuración

- **Decisión**: `TRIAGE_LLM_TIMEOUT_SECONDS` (default 10), `GEMINI_MODEL` (default `gemini-2.5-flash`, igual que el detector), `max_retries=0`, `temperature=0`. Sin `GEMINI_API_KEY` el nodo `reason_triage` registra el error sin llamar a red.
- **Justificación**: clarificación 3; reutiliza variables ya presentes en `docker-compose.yml`.
- **Alternativas**: 20 s del detector de duplicados (demasiado para triaje interactivo).

## 7. Cableado en la fábrica

- **Decisión**: `create_incident_service()` construye el repositorio y: con `GEMINI_API_KEY` crea `LangGraphTriageAgent(semantic_search, fallback=RuleBasedTriageClassifier("heuristic_fallback"))`; sin clave, `RuleBasedTriageClassifier("heuristic_fallback")`. `semantic_search` es `PgVectorIncidentSemanticStore` solo con `DATABASE_URL=postgresql://` y clave; si no, `None`.
- **Justificación**: la fábrica es el composition root (Principio II); el import del adaptador pgvector se hace de forma perezosa para no exigir `psycopg`/pgvector en SQLite.
- **Alternativas**: leer el entorno dentro del agente (acopla el adaptador al entorno; no es testeable).

## 8. Pruebas offline

- **Decisión**: dobles en memoria `FakeSemanticSearch` (implementa `IncidentSemanticSearchPort`) y `FakeStructuredLLM` (expone `with_structured_output(schema)` → objeto con `invoke(prompt)` determinista; variantes: respuesta válida, excepción, timeout simulado con `TimeoutError`, literal inválido). El LLM se inyecta por el parámetro `llm` del agente. Repositorio SQLite en memoria por prueba. REST con `TestClient`, CLI con `CliRunner`, MCP llamando a `server.tool_functions`.
- **Justificación**: Constitución V/VI y skill `bdd-acceptance`.
- **Alternativas**: parchear `ChatGoogleGenerativeAI` (más frágil que inyectar).

## 9. Compatibilidad

- **Decisión**: solo se añaden claves; `TriageResponseSchema` gana `strategy: str = "heuristic"` y `similar_incident_ids: list[str] = []`. Los CLI/MCP usan `asdict`, donde la tupla se serializa como lista JSON.
- **Justificación**: FR-006; las pruebas existentes no se tocan.
- **Alternativas**: versionar la ruta (innecesario al ser cambios aditivos).
