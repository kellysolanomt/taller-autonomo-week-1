# Plan de Implementación: Evaluación comparativa del agente de triaje frente al motor por reglas

**Rama**: `006-triage-agent-evals` | **Fecha**: 2026-12-09 | **Spec**: [spec.md](./spec.md)

**Entrada**: Especificación en `specs/006-triage-agent-evals/spec.md` (6 clarificaciones, 13
escenarios BDD). Solicitud del plan: implementar `evals/datasets/triage_golden.json`,
`evals/scorers/triage_scorers.py`, `evals/run_triage_eval.py` y las pruebas 100 % offline en
`tests/test_week4_triage_evals.py`.

## Resumen

Se añade un arnés de evaluación de triaje en `evals/`, gemelo del de duplicados
(`evals/run_dedup_eval.py`, `evals/scorers/dedup_scorers.py`), sin tocar `src/`:

- **Golden Dataset** `evals/datasets/triage_golden.json`: 10 casos `TRIAGE-01`…`TRIAGE-10`
  (FR-001) con `inputs` = `{incident_id, raw_text}` y `expectations` =
  `{severity, recommended_team, expected_agent_strategy, notes}`.
- **Scorers** `evals/scorers/triage_scorers.py`: `severity_exact_match`, `team_exact_match`,
  `domain_contract_and_strategy` (`@scorer` → `Feedback` `yes`/`no`) y
  `build_triage_rationale_judge(judge_model=None)` (`make_judge`, `gemini:/<modelo>`).
- **Runner** `evals/run_triage_eval.py`: valida el dataset y el entorno, prepara `db-eval` con
  `prepare_eval_environment()`, y ejecuta en el experimento `incidentops-triage-evals` las
  corridas `triage_rules_baseline` (`RuleBasedTriageClassifier(strategy="heuristic_baseline")`) y
  `triage_langgraph_agent` (`LangGraphTriageAgent` + `PgVectorIncidentSemanticStore` sobre
  `db-eval`). `--skip-judge` deja solo los deterministas; `--audit` calcula la concordancia del
  juez con la auditoría humana.
- **Pruebas** `tests/test_week4_triage_evals.py`: 13 `test_bdd_*` (uno por escenario) más
  pruebas unitarias de soporte, sin red, Docker, MLflow ni Gemini.

## Contexto Técnico

**Lenguaje/Versión**: Python >= 3.10 (uv)

**Dependencias principales**: `mlflow>=3.14.0` (instalado 3.18.0; `mlflow.genai.evaluate`,
`@scorer`, `make_judge`, `Feedback`), `psycopg`, `langgraph` / `langchain-google-genai` (agente ya
existente). **Sin dependencias nuevas**.

**Almacenamiento**: `db-eval` (PostgreSQL + pgvector, `:5433/incidentops_eval`, perfil `eval`)
para el corpus canónico de 8 incidentes; servidor MLflow (`:5000`, almacén SQLite en volumen)
para corridas, trazas y assessments. Los datos versionados son JSON en `evals/datasets/`.

**Pruebas**: pytest, 100 % offline; dobles de clasificador, de MLflow (`monkeypatch`) y de
`prepare_eval_environment`; sockets bloqueados al construir el juez (patrón de
`tests/test_week4_dedup_evals.py`).

**Plataforma**: estación local con `docker compose --profile eval` (ADR-007).

**Tipo de proyecto**: script de evaluación (CLI `python -m evals.run_triage_eval`) fuera del
núcleo hexagonal.

**Metas de rendimiento**: ejecución completa con juez < 5 min para 10 casos × 2 corridas
(SC-001); con `--skip-judge`, dominada por las 10 llamadas del agente.

**Restricciones**: cero escrituras en `db` (SC-004); cero cambios en `src/` (FR-004a);
métricas deterministas reproducibles (SC-003); el juez no ve las expectativas (FR-008).

**Alcance**: 3 archivos nuevos en `evals/`, 1 archivo de pruebas, 1 archivo de auditoría humana
opcional, 2 ajustes menores en `evals/` (exportar scorers en `evals/scorers/__init__.py` y
reconocer las claves de triaje en `evals/inspect_eval.py`).

## Constitution Check

*Puerta previa a Phase 0; reevaluada tras el diseño.*

| Principio (v1.4.0) | Cumplimiento | Estado |
|---|---|---|
| I. Núcleo determinista | El dominio no cambia; `classify_incident_report` es la línea base a través de `RuleBasedTriageClassifier`. | ✅ |
| II. Hexagonal estricta | Todo el código vive en `evals/`; instancia adaptadores de salida concretos desde `evals/`, lo que permite el Principio II v1.4.0, y `src/` no depende de `evals/`. `mlflow` no entra en `src/domain/`, `src/application/` ni `src/adapters/inbound/`. | ✅ |
| III. Stack | Sin dependencias nuevas; SQL solo a través de `evals/seed_corpus.py` ya existente. | ✅ |
| IV. Ruff | `uv run ruff check src/` no se ve afectado (no hay cambios en `src/`); `TID251` sigue prohibiendo `mlflow` en las tres capas. | ✅ |
| V. Pruebas BDD offline | 13 `test_bdd_*` 1:1 con la spec; sin red, credenciales ni contenedores; `tests/conftest.py` ya borra `GEMINI_API_KEY`. | ✅ |
| VI. Clasificadores con IA | Se evalúan tal cual: el agente con su respaldo `RuleBasedTriageClassifier("heuristic_fallback")`, igual que `create_triage_classifier`. | ✅ |
| VII. Evaluación aislada | Perfil `eval` (`db-eval` + `mlflow`); guarda `assert_safe_eval_dsn` antes de cualquier escritura; scorers deterministas + juez parametrizado por `GEMINI_JUDGE_MODEL`; auditoría humana con umbral 16/20. | ✅ |

**Reevaluación post-diseño**: sin violaciones; `Complexity Tracking` vacío.

## Project Structure

### Documentation (this feature)

```text
specs/006-triage-agent-evals/
├── plan.md              # Este archivo
├── research.md          # Phase 0: decisiones técnicas
├── data-model.md        # Phase 1: dataset, salidas, feedback, auditoría
├── quickstart.md        # Phase 1: guía de validación
├── contracts/
│   └── triage-eval-contract.md   # CLI del runner, firmas de scorers, esquemas JSON
├── checklists/
│   └── requirements.md
└── tasks.md             # Phase 2 (/speckit-tasks; no lo crea este comando)
```

### Source Code (repository root)

```text
evals/
├── datasets/
│   ├── triage_golden.json          # NUEVO: 10 casos TRIAGE-01…TRIAGE-10
│   └── triage_human_audit.json     # NUEVO (opcional): 20 calificaciones humanas yes/no
├── scorers/
│   ├── __init__.py                 # AJUSTE: exporta los 4 scorers de triaje
│   ├── dedup_scorers.py            # sin cambios
│   └── triage_scorers.py           # NUEVO: 3 @scorer + build_triage_rationale_judge
├── inspect_eval.py                 # AJUSTE: _STRUCTURED_KEYS incluye claves de triaje
├── run_dedup_eval.py               # sin cambios
├── run_triage_eval.py              # NUEVO: runner de comparación
└── seed_corpus.py                  # sin cambios (prepare_eval_environment, guardas)

tests/
└── test_week4_triage_evals.py      # NUEVO: 13 test_bdd_* + unitarias, offline

src/                                # SIN CAMBIOS (verificado por test_bdd del Escenario 1)
```

**Structure Decision**: se replica el layout del arnés de duplicados de Semana 4 para que ambos
compartan siembra (`evals/seed_corpus.py`), inspección (`evals/inspect_eval.py`) y convenciones de
MLflow. El runner no pasa por `factory.create_triage_classifier` porque esa fábrica no recibe el
almacén semántico de `db-eval` desde fuera; construye los dos clasificadores igual que ella
(research.md, Decisión 7).

## Complexity Tracking

Sin violaciones de la Constitución que justificar.
