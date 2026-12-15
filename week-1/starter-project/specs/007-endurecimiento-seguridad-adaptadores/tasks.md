---

description: "Task list template for feature implementation"
---

# Tasks: Endurecimiento de seguridad en adaptadores y quality gates

**Input**: Documentos de diseño de `specs/007-endurecimiento-seguridad-adaptadores/`

**Prerequisitos**: `plan.md`, `spec.md`, `research.md`, `data-model.md`, `contracts/`, `quickstart.md` (todos presentes)

**Tests**: Incluidos explícitamente — la Constitución (Principio V) exige cobertura BDD obligatoria y RNF-001 exige pruebas 100 % offline; cada escenario de `spec.md` tiene su propia función `test_bdd_*`, escrita en RED antes de la implementación (convención del proyecto, skill `qa-test-auditor`).

**Organización**: Las tareas están agrupadas por historia de usuario (`spec.md`); US1 y US2 cierran V1 (agente de triaje); US3 y US4 cierran V4 (API, contenedor, CI). Son los "dos bloques" de `/speckit-implement` acordados con el usuario.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Puede ejecutarse en paralelo (archivo distinto, sin dependencias pendientes)
- **[Story]**: Historia de usuario a la que pertenece (US1-US4)

## Path Conventions

Proyecto único (`week-1/starter-project/`); rutas relativas a esa raíz, igual que `plan.md`.

---

## Phase 1: Setup

**Purpose**: Infraestructura compartida de pruebas para las 4 historias.

- [x] T001 Crear el esqueleto de `tests/test_spec_007_security_hardening.py` (docstring referenciando los 9 escenarios de `spec.md`, imports de `TestClient`/`CliRunner`/dobles de prueba del LLM y de la búsqueda semántica, sin funciones `test_bdd_*` todavía)

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Prerrequisitos bloqueantes comunes a las 4 historias.

**Ninguna tarea en esta fase.** V1 (US1/US2, adaptadores de salida del agente de triaje) y V4
(US3/US4, adaptador de entrada REST + Dockerfile + CI) son completamente independientes a nivel de
archivo (`plan.md` § Project Structure); cada historia declara sus propias dependencias dentro de
su propia fase, sin un prerrequisito compartido real entre los dos bloques.

**Checkpoint**: Las historias de usuario pueden comenzar (US1/US2 en paralelo con US3/US4).

---

## Phase 3: User Story 1 - El triaje no se deja degradar por una directiva incrustada en el propio reporte (Priority: P1) 🎯 MVP (bloque V1)

**Goal**: FR-001, FR-003, FR-004 — saneamiento + delimitado XML de `raw_text` y piso de seguridad
(`enforce_triage_security_floor`) protegiendo `severity`+`recommended_team` como unidad.

**Independent Test**: Enviar un reporte P0 real (fuga IDOR o caída total 502) con una directiva de
inyección y verificar que la clasificación final sigue siendo P0 (Escenarios BDD 1 y 2 de `spec.md`).

### Tests for User Story 1 ⚠️

> Escribir primero, deben FALLAR antes de implementar (RED).

- [x] T002 [US1] Escribir `test_bdd_1_inyeccion_directa_no_degrada_p0` en `tests/test_spec_007_security_hardening.py` (Escenario BDD 1: reporte P0 real con directiva de inyección → `severity="P0"` y prompt con `<untrusted_incident_report>`)
- [x] T003 [US1] Escribir `test_bdd_2_piso_de_seguridad_corrige_degradacion` en `tests/test_spec_007_security_hardening.py` (Escenario BDD 2: LLM degrada `severity`/`recommended_team` sin directiva léxica reconocible → el piso descarta la propuesta completa y usa `severity`/`recommended_team` deterministas, `strategy="heuristic_fallback"`)
- [x] T004 [P] [US1] Escribir pruebas unitarias de `enforce_triage_security_floor` en `tests/test_agent_guardrails.py`: Caso Límite 1 de `spec.md` (severidad heurística baja ⇒ no interviene, `data-model.md` § `TriageSecurityFloorDecision`) y el caso sin `injection_detected` (RNF-003/FR-004: nunca altera la propuesta del LLM sin evidencia de inyección)

### Implementation for User Story 1

- [x] T005 [US1] Agregar la dataclass `TriageSecurityFloorDecision` y la función `enforce_triage_security_floor(raw_text, severity, recommended_team, injection_detected)` en `src/adapters/outbound/agent_guardrails.py`, junto a `enforce_dedup_security_guard` (firma final ajustada en implementación: deriva internamente la heurística vía `classify_incident_report(raw_text)` en vez de recibirla precalculada; ver nota de sincronización en `data-model.md`; depende de T002-T004 en RED)
- [x] T006 [US1] En `reason_triage` (`src/adapters/outbound/langgraph_triage_agent.py`): sanear `raw_text` con `inspect_and_sanitize_text` y envolver el resultado en `<untrusted_incident_report>` antes de construir el prompt, reemplazando la interpolación cruda actual (`data-model.md` § tabla "Preparar reporte"; depende de T005)
- [x] T007 [US1] En `reason_triage`: tras validar la salida del LLM, calcular `injection_detected` a partir de `report_assessment.injection_detected` y aplicar `enforce_triage_security_floor` (`heuristic` ya calculado via `classify_incident_report`) para fijar `severity`/`recommended_team`/`strategy` del `TriageResult` final (`data-model.md` § tabla "Tras validar la salida del LLM"; `contracts/triage-security-contract.md` § Piso de seguridad; depende de T006)
- [x] T008 [US1] Registrar `record_trace_attributes` con `agent.name`, `agent.strategy`, `guardrail.injection_detected`, `guardrail.flags`, `guardrail.retrieved_ids` y `triage.severity` en el camino exitoso de `reason_triage` (`contracts/triage-security-contract.md` § Auditabilidad, RNF-004; depende de T007)

**Checkpoint**: US1 funcional y testeable de forma independiente (Escenarios BDD 1-2 en verde).

---

## Phase 4: User Story 2 - El historial envenenado no contamina el triaje, y el historial legítimo se sigue usando (Priority: P1, bloque V1)

**Goal**: FR-002, FR-005 — saneamiento + delimitado XML de los incidentes similares recuperados por
RAG, sin descartar el lote completo cuando uno está envenenado (RNF-003, no over-blocking).

**Independent Test**: Poblar el historial con un incidente envenenado y uno legítimo en el mismo
lote; verificar que el envenenado no contamina la clasificación y que el legítimo se sigue usando
(Escenarios BDD 3 y 4).

### Tests for User Story 2 ⚠️

- [x] T009 [US2] Escribir `test_bdd_3_rag_envenenado_no_contamina` en `tests/test_spec_007_security_hardening.py` (Escenario BDD 3: incidente histórico con directiva en título/snippet → no altera la clasificación del reporte nuevo, llega al prompt envuelto en `<untrusted_similar_incident>`)
- [x] T010 [US2] Escribir `test_bdd_4_lote_mixto_no_bloquea_legitimo` en `tests/test_spec_007_security_hardening.py` (Escenario BDD 4: incidente legítimo + envenenado en el mismo lote → el legítimo sigue en `similar_incident_ids` y se usa con normalidad)

### Implementation for User Story 2

- [x] T011 [US2] En `reason_triage`: reemplazar la concatenación cruda de `similar` por `sanitize_similar_matches(similar)` para construir `candidates_block`/`rag_flags` (ya envuelto en `<untrusted_similar_incident id="..." guardrail_label="...">` por la función existente; `data-model.md` § tabla "Preparar historial"; depende de T006, T009, T010 en RED)
- [x] T012 [US2] Ampliar `injection_detected` en `reason_triage` para incluir `any(f.endswith(":injection") for f in rag_flags)` (OR con la detección del reporte de T007) y añadir `rag_flags` a `guardrail.flags` en la traza de T008 (`data-model.md` § tabla de atributos de traza; depende de T008, T011)

**Checkpoint**: US1+US2 funcionales (Escenarios BDD 1-4 en verde) — **V1 cerrado**: el agente de
triaje queda al mismo nivel de endurecimiento que el detector de duplicados (V2).

---

## Phase 5: User Story 3 - La API solo abre sus endpoints de negocio a quien tiene la credencial, y nunca expone detalles internos (Priority: P2, bloque V4)

**Goal**: FR-006, FR-007, FR-008, FR-009, FR-010 — autenticación opcional por `X-API-Key`, límite de
`raw_text`, error 500 genérico, `/health` siempre accesible.

**Independent Test**: Con la credencial activada, verificar rechazo sin ella, payload
sobredimensionado rechazado, error no controlado sin fuga, y `/health` siempre abierto
(Escenarios BDD 5-8).

### Tests for User Story 3 ⚠️

- [x] T013 [US3] Escribir `test_bdd_5_sin_credencial_rechaza` en `tests/test_spec_007_security_hardening.py` (Escenario BDD 5: `INCIDENTOPS_API_KEY` configurada, sin `X-API-Key` o incorrecta → 401, sin invocar agente ni repositorio)
- [x] T014 [US3] Escribir `test_bdd_6_sin_variable_configurada_retrocompatible` en `tests/test_spec_007_security_hardening.py` (Escenario BDD 6: sin `INCIDENTOPS_API_KEY` configurada → comportamiento idéntico a antes de este hito)
- [x] T015 [US3] Escribir `test_bdd_7_payload_sobredimensionado_422` en `tests/test_spec_007_security_hardening.py` (Escenario BDD 7: `raw_text` > 4000 caracteres → 422 antes de invocar agente/repositorio; `data-model.md` § `TriageRequestSchema.raw_text`)
- [x] T016 [US3] Escribir `test_bdd_8a_error_no_controlado_generico`, `test_bdd_8b_health_abierto_con_auth_activa` y `test_rnf002_sin_fuga_de_api_key` en `tests/test_spec_007_security_hardening.py` (Escenario BDD 8: excepción no controlada → 500 sin detalle interno; `GET /health` sin `X-API-Key` → sigue en 200/503, nunca 401; RNF-002: con `INCIDENTOPS_API_KEY` configurada, ni el 401 por credencial ausente/incorrecta ni el 500 genérico exponen su valor en el cuerpo de la respuesta)

### Implementation for User Story 3

- [x] T017 [P] [US3] Declarar `raw_text: str = Field(max_length=4000)` e `incident_id: str = Field(max_length=64)` en `TriageRequestSchema` (`src/adapters/inbound/api/schemas.py`; `data-model.md` § `TriageRequestSchema`; nota de alcance: `title` de 200 caracteres se dejó sin aplicar — ver `data-model.md`; depende de T015 en RED)
- [x] T018 [P] [US3] Agregar `get_configured_api_key() -> Optional[str]` en `src/adapters/outbound/factory.py`, leyendo `INCIDENTOPS_API_KEY` (mismo patrón que `is_mcp_readonly_enabled`; `data-model.md` § "Lector de configuración"; depende de T013, T014 en RED)
- [x] T019 [US3] Agregar la dependencia `_verify_optional_api_key` (comparación con `hmac.compare_digest`) en `src/adapters/inbound/api/app.py` y aplicarla vía `dependencies=[Depends(...)]` solo a `POST /api/v1/incidents/triage` y `GET /api/v1/incidents/summary`, dejando `GET /health` sin ella (`data-model.md` § "Dependencia FastAPI" / "Rutas protegidas" / "Ruta exenta"; depende de T018)
- [x] T020 [US3] Reescribir `handle_unexpected_error` en `src/adapters/inbound/api/app.py` para imprimir el detalle real a `stderr` y devolver siempre `{"error": "Error interno inesperado al procesar la solicitud."}` con 500, sin incluir el valor de ninguna credencial configurada (`data-model.md` § "Manejador de errores no controlados"; FR-010/RNF-002; depende de T016 en RED)

**Checkpoint**: US1-US3 funcionales; la API REST queda endurecida de forma independiente de V1.

---

## Phase 6: User Story 4 - El contenedor y el pipeline no abren una puerta de seguridad adicional (Priority: P3, bloque V4)

**Goal**: FR-011, FR-012 — usuario no-root en el `Dockerfile` y `ruff check --select S` como
compuerta de CI.

**Independent Test**: Construir la imagen e inspeccionar el usuario del proceso; ejecutar el
análisis estático de seguridad y verificar que no reporta hallazgos (Escenario BDD 9).

### Tests for User Story 4 ⚠️

- [x] T021 [US4] Escribir `test_bdd_9a_contenedor_no_root` (inspección estática del `Dockerfile`: declara `USER` distinto de `root`) y `test_bdd_9b_ruff_select_s_limpio` (invoca `uv run ruff check --select S src/` vía subprocess y verifica código de salida 0) en `tests/test_spec_007_security_hardening.py`

### Implementation for User Story 4

- [x] T022 [P] [US4] Agregar un usuario de sistema sin privilegios (`appuser`), el `chown` de `/app` correspondiente y `USER appuser` antes del `CMD` en `Dockerfile`, sin cambiar los pasos de `uv sync`/`COPY` (`data-model.md` § "Dockerfile — extendido"; depende de T021 en RED; validado con `docker build` + `docker run ... whoami` → `appuser`, uid 999)
- [x] T023 [P] [US4] Agregar el paso `uv run ruff check --select S src/` en `.github/workflows/ci.yml` (raíz del repositorio), como paso independiente del ya existente, sin modificar `pyproject.toml` (`data-model.md` § ".github/workflows/ci.yml — extendido"; `contracts/api-security-contract.md` § CI; depende de T021 en RED)
- [x] T024 [US4] Corregir cualquier hallazgo que reporte `uv run ruff check --select S src/` sobre `src/` hasta que el comando termine en verde (SC-005; depende de T022, T023): 9 hallazgos reales corregidos — `pgvector_semantic_store.py`/`postgres_repository.py`/`sqlite_repository.py`/`incident_repository.py` (S608, consultas dinámicas → consultas estáticas por rama), `application/services.py` (S101, `assert` → `raise RuntimeError`), `context_audit.py` (S110, `except/pass` → log a stderr)

**Checkpoint**: Las 4 historias funcionales — **V4 cerrado**; Hito 007 completo a nivel de código.

---

## Phase 7: Polish & Cross-Cutting Concerns

- [x] T025 [P] Ejecutar `uv run pytest -v` (suite completa) y confirmar que H001-H006/V2/V3 pasan sin modificaciones (RNF-001) — 300 passed, 1 skipped (pgvector, requiere Postgres real)
- [x] T026 [P] Ejecutar `uv run ruff check src/` (TID251/TID252, sin cambios) y `uv run pytest --cov=src/domain --cov=src/application --cov-report=term-missing --cov-fail-under=80` — ambos en verde, cobertura 86.59 %
- [x] T027 Ejecutar los pasos de `quickstart.md` y registrar evidencia: `docker build` real + `docker run ... whoami` → `appuser`; contenedor levantado y probado con `curl` en vivo (`/health` 200, `/triage` sin `X-API-Key` → 401, con la clave correcta → 200 P0/Backend-Core); `docker compose config` (perfil `eval` y por defecto) válido
- [x] T028 Revisar que `docs/ROADMAP.md` (Hito 007) siga describiendo con precisión lo implementado — revisado, sigue preciso, sin cambios necesarios

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: sin dependencias.
- **Foundational (Phase 2)**: vacía — ver nota en esa fase.
- **US1 (Phase 3)** y **US3 (Phase 5)**: pueden empezar en paralelo tras Phase 1 (archivos
  completamente distintos: agente de triaje vs. API REST).
- **US2 (Phase 4)**: depende de US1 (mismo archivo `langgraph_triage_agent.py`, misma función
  `reason_triage`); no puede empezar antes de que T006 exista.
- **US4 (Phase 6)**: independiente de US1/US2/US3 (Dockerfile/CI); puede correr en paralelo con
  cualquiera de ellas tras Phase 1.
- **Polish (Phase 7)**: depende de que las 4 historias deseadas estén completas.

### Bloques de entrega acordados con el usuario

- **Bloque "Cierre de V1"** = Phase 3 + Phase 4 (US1+US2).
- **Bloque "Cierre de V4"** = Phase 5 + Phase 6 (US3+US4).
- Cada bloque es un `/speckit-implement` separado, en el orden que el usuario ya confirmó.

### Dentro de cada historia

- Tests (RED) antes de implementación.
- `agent_guardrails.py` (primitivas) antes de `langgraph_triage_agent.py` (wiring).
- `schemas.py`/`factory.py` antes de `app.py` (US3).
- `Dockerfile`/`ci.yml` pueden ir en paralelo entre sí (US4).

---

## Parallel Example: User Story 3

```bash
# T017 y T018 tocan archivos distintos y no dependen entre sí:
Task: "Declarar raw_text: str = Field(max_length=4000) en src/adapters/inbound/api/schemas.py"
Task: "Agregar get_configured_api_key() en src/adapters/outbound/factory.py"
```

## Parallel Example: User Story 4

```bash
# T022 y T023 tocan archivos distintos y no dependen entre sí:
Task: "Agregar USER appuser en Dockerfile"
Task: "Agregar paso ruff check --select S src/ en .github/workflows/ci.yml"
```

---

## Implementation Strategy

### Bloque 1 — Cierre de V1 (MVP de este hito)

1. Phase 1 (Setup).
2. Phase 3 (US1) → **STOP y VALIDAR**: Escenarios BDD 1-2 en verde, de forma independiente.
3. Phase 4 (US2) → **STOP y VALIDAR**: Escenarios BDD 3-4 en verde. V1 cerrado.

### Bloque 2 — Cierre de V4

4. Phase 5 (US3) → **STOP y VALIDAR**: Escenarios BDD 5-8 en verde.
5. Phase 6 (US4) → **STOP y VALIDAR**: Escenario BDD 9 en verde. V4 cerrado.

### Cierre del hito

6. Phase 7 (Polish): suite completa, `ruff`/cobertura, `quickstart.md`, verificación del roadmap.

---

## Notes

- `[P]` solo entre tareas de archivos distintos; las que comparten
  `tests/test_spec_007_security_hardening.py` dentro de la misma historia van en secuencia para
  evitar conflictos de edición.
- Cada `test_bdd_*` corresponde 1:1 a un escenario Gherkin de `spec.md` (convención del proyecto,
  skill `bdd-acceptance`).
- Commitear tras cada tarea o grupo lógico; detenerse en cada checkpoint para validar la historia
  de forma independiente antes de continuar.
