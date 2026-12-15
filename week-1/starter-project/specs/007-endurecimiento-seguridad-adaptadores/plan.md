# Implementation Plan: Endurecimiento de seguridad en adaptadores y quality gates

**Branch**: `007-endurecimiento-seguridad-adaptadores` | **Date**: 2026-12-14 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/007-endurecimiento-seguridad-adaptadores/spec.md`

## Summary

Cerrar V1 (inyección directa e Indirect RAG Poisoning en `LangGraphTriageAgent`) y V4 (seguridad
OWASP en la API HTTP, el contenedor y el análisis estático), generalizando el patrón de guardrails
que ya existe para la deduplicación semántica (`src/adapters/outbound/agent_guardrails.py`,
`langgraph_duplicate_detector.py`) hacia el agente de triaje, y añadiendo controles de frontera en
los adaptadores primarios REST y de infraestructura (Dockerfile, CI). Ningún cambio toca
`src/domain/` ni `src/application/`: todo vive en `src/adapters/outbound/` (guardrails, piso de
seguridad, observabilidad), `src/adapters/inbound/api/` (autenticación, límites, errores) y
artefactos de infraestructura (`Dockerfile`, `.github/workflows/ci.yml`).

## Technical Context

**Language/Version**: Python >= 3.10 (gestionado con `uv`); imagen de contenedor `python:3.12-slim`.

**Primary Dependencies**: FastAPI + Pydantic v2 (REST), LangGraph + `langchain-google-genai`
(agente de triaje, sin cambios de versión), MLflow vía `src/adapters/outbound/observability.py`
(trazabilidad opt-in, ya integrada), `hmac`/`os` de la biblioteca estándar (comparación de
credencial, sin dependencia nueva), Ruff (`ruff>=0.17.6`, ya en `dependency-groups.dev`, el
conjunto de reglas `S` viene incluido sin paquete adicional).

**Storage**: SQLite/PostgreSQL dual — sin cambios (ADR-004); esta feature no toca persistencia.

**Testing**: `pytest` + `pytest-cov` (gate `--cov-fail-under=80` sobre `src/domain`+
`src/application`, ya activo en CI); nuevas pruebas BDD en `tests/test_spec_007_security_hardening.py`
(estilo `test_bdd_*`, 1:1 con los 9 escenarios de `spec.md`), 100 % offline con dobles del LLM y de
la búsqueda semántica (RNF-001).

**Target Platform**: Linux server (contenedor `api` de `docker-compose.yml`) + CI en
`ubuntu-latest` (`.github/workflows/ci.yml`, en la raíz del repo, fuera de
`week-1/starter-project/`).

**Project Type**: Single project (arquitectura hexagonal ya establecida; sin frontend).

**Performance Goals**: Sin meta nueva de throughput/latencia. El saneamiento de texto
(`inspect_and_sanitize_text`) y el piso de seguridad (`enforce_triage_security_floor`) son
operaciones en memoria O(longitud del texto), sin I/O ni llamadas de red adicionales; no cambian el
perfil de latencia dominado hoy por la llamada al LLM.

**Constraints**: Determinismo de pruebas (RNF-001); sin fuga de secretos en errores/logs
(RNF-002); sin over-blocking de casos benignos (RNF-003); auditabilidad opt-in sin bloquear el
servicio (RNF-004, reutiliza `observability.record_trace_attributes`, best-effort y no-op si
`MLFLOW_TRACING_ENABLED=false`); paridad hexagonal (ADR-003) y guardrails confinados a adaptadores
(ADR-008, Constitución v1.5.0 Principios I, II, VI, VIII, IX).

**Scale/Scope**: 4 historias de usuario, 9 escenarios BDD, 12 FR + 4 RNF. Toca 2 adaptadores de
salida (`agent_guardrails.py` extendido, `langgraph_triage_agent.py` extendido), 1 adaptador de
entrada (`api/app.py` + `api/schemas.py`), 1 punto de cableado (`factory.py`), 1 `Dockerfile` y 1
workflow de CI.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principio / restricción | Evaluación |
|---|---|
| I. Núcleo Determinista Único | **PASS** — no se añade ni reinterpreta ninguna regla de triaje/SLA; el piso de seguridad solo compara dos resultados ya calculados por el dominio (`classify_incident_report`) y por el LLM, sin reimplementar la tabla de precedencia de síntomas. |
| II. Arquitectura Hexagonal Estricta (ADR-003) | **PASS** — guardrails y piso de seguridad quedan en `src/adapters/outbound/`; autenticación/límites/errores quedan en `src/adapters/inbound/api/`; `src/domain/` y `src/application/` no se tocan. |
| III. Gobernanza del Stack | **PASS** — sin motor nuevo de persistencia ni dependencia nueva (comparación de credencial vía `hmac`, stdlib). |
| IV. Verificación Estática (Ruff) | **PASS (gate que esta feature añade)** — `uv run ruff check --select S src/` es una compuerta nueva que este hito introduce; antes de considerar el hito cerrado debe pasar en verde (verificación en `/speckit-implement`, no en este plan). |
| V. Pruebas BDD + cobertura ≥80 % | **PASS con nota** — el gate `--cov-fail-under=80` ya mide solo `src/domain`+`src/application` (`ci.yml` existente); el código nuevo de esta feature vive en adaptadores y **no** cuenta para ese umbral — se cubre igual con pruebas BDD dedicadas (RNF-001), sin que la Constitución lo exija como parte del 80 %. |
| VI. Clasificadores de Triaje con IA (ADR-006) | **PASS** — `LangGraphTriageAgent` sigue en `src/adapters/outbound/` implementando `TriageClassifierPort`; el piso de seguridad no cambia su topología de grafo (3 nodos, sin cambios) ni su contrato de fallback. |
| VIII. Guardrails de Agentes LLM (ADR-008) | **Implementado por este plan** — es exactamente la generalización que el principio exige: el mecanismo ya usado para deduplicación se reutiliza para triaje, sin una variante paralela. |
| IX. Mínimo Privilegio por Defecto | **N/A para esta feature** — `POST /api/v1/incidents/triage` y `GET /api/v1/incidents/summary` son operaciones de solo cómputo/lectura (no persisten estado); el principio IX rige capacidades de *escritura* en adaptadores primarios (hoy, `create_incident` vía MCP), que esta feature no modifica. La autenticación por `X-API-Key` es un control adicional de OWASP/control de acceso (V4), complementario pero distinto del alcance de IX. |
| Restricción "Seguridad de agentes LLM y adaptadores primarios" | **PASS** — FR-001/002/003/005 son exactamente esa restricción aplicada al agente de triaje. |

Sin violaciones que requieran justificación en Complexity Tracking.

**Re-chequeo post-diseño (Fase 1)**: `research.md`, `data-model.md` y los `contracts/` no
introducen ningún artefacto nuevo fuera de `src/adapters/`, `Dockerfile` o CI; la tabla anterior
sigue vigente sin cambios después del diseño detallado.

## Project Structure

### Documentation (this feature)

```text
specs/007-endurecimiento-seguridad-adaptadores/
├── plan.md              # Este archivo
├── research.md          # Fase 0: decisiones técnicas
├── data-model.md         # Fase 1: contratos de datos y funciones
├── quickstart.md         # Fase 1: guía de validación manual
├── contracts/
│   ├── triage-security-contract.md   # V1: guardrails + piso de seguridad + trazas
│   └── api-security-contract.md      # V4: X-API-Key, límites, errores, /health
├── checklists/
│   └── requirements.md
└── tasks.md              # Fase 2 (/speckit-tasks, no este comando)
```

### Source Code (repository root)

Proyecto único (sin frontend); estructura hexagonal ya existente, sin nuevas carpetas:

```text
week-1/starter-project/
├── src/
│   ├── adapters/
│   │   ├── outbound/
│   │   │   ├── agent_guardrails.py        # + enforce_triage_security_floor (V1)
│   │   │   ├── langgraph_triage_agent.py  # reason_triage reutiliza guardrails + piso + trazas (V1)
│   │   │   ├── observability.py           # sin cambios; ya expone record_trace_attributes
│   │   │   └── factory.py                 # + lector de INCIDENTOPS_API_KEY (V4)
│   │   └── inbound/
│   │       └── api/
│   │           ├── app.py       # + dependencia de autenticación, manejador 500 genérico (V4)
│   │           └── schemas.py   # + max_length=4000 en TriageRequestSchema.raw_text (V4)
│   └── domain/ , application/   # sin cambios
├── tests/
│   └── test_spec_007_security_hardening.py   # nuevo: 1 test_bdd_* por escenario
├── Dockerfile            # + usuario sin privilegios (V4)
└── (repo root)
    └── .github/workflows/ci.yml   # + paso `ruff check --select S src/` (V4)
```

**Structure Decision**: Proyecto único existente (arquitectura hexagonal). No se crean carpetas ni
módulos nuevos de primer nivel; todos los cambios extienden archivos ya designados por ADR-008 y
ADR-003 para cada tipo de responsabilidad (guardrails/outbound, autenticación/inbound,
infraestructura/raíz del repo).

## Complexity Tracking

*Sin violaciones de la Constitución que requieran justificación.*
