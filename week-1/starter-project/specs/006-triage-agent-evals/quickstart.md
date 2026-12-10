# Quickstart: validar la evaluación de triaje

Todos los comandos se ejecutan desde `week-1/starter-project/`. Contrato completo en
[contracts/triage-eval-contract.md](./contracts/triage-eval-contract.md).

## 1. Verificación offline (sin Docker, red ni credenciales)

```bash
uv run pytest -v tests/test_week4_triage_evals.py
uv run pytest -v
uv run ruff check src/
```

**Esperado**: las 13 pruebas `test_bdd_*` y las unitarias pasan; la suite completa sigue en
verde; Ruff sin violaciones `TID251`/`TID252`.

## 2. Levantar el entorno de evaluación

```bash
docker compose --profile eval up -d db-eval mlflow
```

En `.env`:

```text
GEMINI_API_KEY=<clave>
EVAL_DATABASE_URL=postgresql://incidentops:incidentops@localhost:5433/incidentops_eval
MLFLOW_TRACKING_URI=http://localhost:5000
GEMINI_JUDGE_MODEL=gemini-2.5-flash
```

## 3. Ejecución rápida solo determinista

```bash
uv run --env-file .env python -m evals.run_triage_eval --skip-judge
```

**Esperado**: código 0; "db-eval sembrado con 8 incidentes canónicos"; tabla con
`severity_exact_match/mean`, `team_exact_match/mean`, `domain_contract_and_strategy/mean` y
`heuristic_fallback_count` para ambas corridas. Indicadores conocidos: en la línea base
`domain_contract_and_strategy/mean = 0.000` (por diseño) y `TRIAGE-09`/`TRIAGE-10` fallan
severidad. Repetir el comando debe dar los mismos valores de la línea base (SC-003).

## 4. Ejecución completa con juez

```bash
uv run --env-file .env python -m evals.run_triage_eval
```

**Esperado**: la tabla incluye `triage_rationale_quality/mean`; en MLflow
(<http://localhost:5000>, experimento `incidentops-triage-evals`) cada corrida registra
`judge_model = gemini:/gemini-2.5-flash` y cada traza tiene 4 assessments.

## 5. Informe caso por caso

```bash
uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-triage-evals --output evals/triage_report.md
```

**Esperado**: tabla comparativa y, por caso, salida estructurada (`severity`,
`recommended_team`, `strategy`, `similar_incident_ids`), justificación y los 4 feedback.

## 6. Auditoría humana del juez

1. Copiar en `evals/datasets/triage_human_audit.json` los `run_id` de la ejecución del paso 4.
2. Calificar `yes`/`no` las 20 justificaciones con el criterio de FR-008.
3. Ejecutar:

```bash
uv run --env-file .env python -m evals.run_triage_eval --audit
```

**Esperado**: porcentaje de concordancia sobre 20; advertencia si es menor que 80 % (16/20); con
etiquetas pendientes, la lista de pendientes en lugar del porcentaje.

## 7. Comprobaciones de seguridad

```bash
EVAL_DATABASE_URL=postgresql://incidentops:incidentops@localhost:5432/incidentops \
  uv run python -m evals.run_triage_eval --skip-judge
git status --short src/
```

**Esperado**: código 1 con mensaje "insegura" y ninguna corrida nueva en MLflow; `git status`
no muestra cambios en `src/`.
