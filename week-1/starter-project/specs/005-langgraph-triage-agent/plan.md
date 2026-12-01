# Plan de Implementación: Agente de triaje con recuperación semántica y fallback determinista

**Rama**: `005-langgraph-triage-agent` | **Fecha**: 2026-12-01 | **Spec**: [spec.md](./spec.md)

**Entrada**: Especificación en `specs/005-langgraph-triage-agent/spec.md` (con 5 clarificaciones).

## Resumen

Se añade un puerto de salida `TriageClassifierPort` y dos clasificadores en
`src/adapters/outbound/langgraph_triage_agent.py`: `RuleBasedTriageClassifier` (envuelve
`classify_incident_report`) y `LangGraphTriageAgent` (grafo `retrieve_similar_incidents` →
`reason_triage` → `fallback_rule_based`). `IncidentService` recibe el clasificador por constructor
(opcional) y es el único punto de orquestación del respaldo. `TriageResult` gana `strategy` y
`similar_incident_ids` con valores por defecto, por lo que los contratos de Semana 1-3 no cambian.
REST, CLI y MCP exponen los campos nuevos sin lógica propia.

## Contexto Técnico

**Lenguaje/Versión**: Python >= 3.10 (uv)

**Dependencias principales**: FastAPI + Pydantic v2 (REST), Typer (CLI), `mcp` (ADR-005), `langgraph>=1.2.24` y `langchain-google-genai>=4.4.3` (ya en `pyproject.toml`; **sin dependencias nuevas**)

**Almacenamiento**: sin cambios (SQLite/PostgreSQL por `DATABASE_URL`); la búsqueda semántica usa `IncidentSemanticSearchPort` (pgvector) ya existente

**Pruebas**: pytest, 100 % offline (dobles de búsqueda semántica y de LLM, sin red ni Docker)

**Plataforma**: servicio local / contenedor `api` existente

**Tipo de proyecto**: servicio con tres adaptadores primarios (REST, CLI, MCP)

**Metas de rendimiento**: espera máxima al proveedor de 10 s por defecto (clarificación 3), configurable con `TRIAGE_LLM_TIMEOUT_SECONDS`

**Restricciones**: dominio puro sin SDKs de IA ni reloj; el triaje responde sin conexión ni cuota (fallback)

**Alcance**: 1 puerto nuevo, 2 clasificadores, 1 campo de cableado en la fábrica, 3 adaptadores de entrada actualizados

## Constitution Check

*Puerta previa a Phase 0; reevaluada tras el diseño.*

| Principio | Evaluación |
|-----------|-----------|
| I. Núcleo determinista único | PASA. `classify_incident_report` no se modifica; solo `TriageResult` gana dos campos con defaults. Ninguna regla de severidad/equipo se reimplementa fuera del dominio. El agente solo propone; los literales los valida contra `SeverityLevel`/`TeamName`. |
| II. Hexagonal estricta | PASA. `TriageClassifierPort` en `src/application/ports.py`; implementaciones en `src/adapters/outbound/`; cableado en `factory.py`; inbound solo traduce. |
| III. Stack | PASA. Sin dependencias nuevas ni cambios de persistencia. |
| IV. Ruff (TID251/TID252) | PASA. El dominio no importa LangGraph/LangChain/MCP (ya prohibidos en `src/domain/ruff.toml`). Verificar con `uv run ruff check src/`. |
| V. BDD offline | PASA. `tests/test_spec_005_triage_agent.py` con dobles; nombres `test_bdd_*`. |
| VI. Clasificadores con IA (ADR-006) | PASA con una precisión: el respaldo ocurre **en dos capas** (ver D1): nodo `fallback_rule_based` dentro del grafo y red de seguridad única en `IncidentService`. |

Sin violaciones: no se requiere sección de Complejidad.

## Decisiones de diseño (resumen; detalle en `research.md`)

- **D1 Respaldo en dos capas.** El grafo degrada por aristas condicionales (falta de clave, error, timeout, salida inválida). `IncidentService` envuelve `classify()` con `try/except` y valida literales; ante cualquier fallo restante usa `classify_incident_report` y marca `strategy="heuristic_fallback"`. Cumple FR-004 y el Principio VI ("único punto de orquestación").
- **D2 Referencia normativa.** La solicitud cita "ADR-005" para la decisión del agente; esa decisión es **ADR-006** (ADR-005 es el adaptador MCP y se respeta para stdout/stderr y docstrings).
- **D3 Ubicación de `RuleBasedTriageClassifier`.** Va en `src/adapters/outbound/langgraph_triage_agent.py` (como se pidió), no en el dominio como sugiere el texto de ADR-006; el dominio conserva `classify_incident_report`. Se anota para ajustar la redacción del ADR.
- **D4 Valor de `strategy` según cableado.** `IncidentService(repo)` sin clasificador → `"heuristic"` (clarificación 1). Fábrica sin `GEMINI_API_KEY` → `RuleBasedTriageClassifier(strategy="heuristic_fallback")`, porque el agente está configurado pero no disponible (Escenario 4). Con clave → `LangGraphTriageAgent`.
- **D5 Búsqueda semántica.** Hoy ningún cableado de la fábrica construye el almacén semántico (solo `build_server(..., semantic_search=)`). La fábrica construye `PgVectorIncidentSemanticStore` solo si `DATABASE_URL` es `postgresql://` y hay clave; en otro caso el agente recibe `None` y `retrieve_similar_incidents` devuelve vacío (Escenario 3).
- **D6 `create_incident` en MCP.** `triage` ya viaja como `asdict(TriageResult)` (incluye ambos campos); además se añade `triage_strategy` en la raíz de la respuesta (espejo de `triage.strategy`) según lo pedido. Solo se añaden claves.

## Estructura del proyecto

### Documentación (esta funcionalidad)

```text
specs/005-langgraph-triage-agent/
├── spec.md
├── plan.md              # este archivo
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   └── triage-contract.md
└── tasks.md             # /speckit-tasks (no lo crea este comando)
```

### Código fuente

```text
src/
├── domain/models.py                       # TriageResult + strategy, similar_incident_ids
├── application/
│   ├── ports.py                           # + TriageClassifierPort
│   └── services.py                        # IncidentService(triage_classifier=None) + red de seguridad
└── adapters/
    ├── outbound/
    │   ├── langgraph_triage_agent.py      # NUEVO: RuleBasedTriageClassifier, LangGraphTriageAgent
    │   └── factory.py                     # create_incident_service(): cableado agente/reglas
    └── inbound/
        ├── api/schemas.py                 # TriageResponseSchema + 2 campos
        ├── api/app.py                     # sin lógica nueva (asdict ya propaga)
        ├── cli.py                         # JSON con 2 campos nuevos
        └── mcp_server.py                  # triage_incident/create_incident + docstrings
tests/
└── test_spec_005_triage_agent.py          # NUEVO: test_bdd_* offline
```

**Decisión de estructura**: se reutiliza el layout hexagonal existente; el único módulo nuevo en `src/` es el adaptador de salida, igual que `langgraph_duplicate_detector.py`.

## Verificación

- `uv run pytest -v` (suite existente intacta + nueva).
- `uv run ruff check src/` sin TID251/TID252.
- Ver `quickstart.md`.
