# Contrato: arnés de evaluación de triaje

Interfaces públicas que deben respetar la implementación y las pruebas. Las estructuras de datos
están en [data-model.md](../data-model.md).

## 1. CLI del runner

```text
uv run --env-file .env python -m evals.run_triage_eval [--skip-judge] [--audit [RUTA]]
```

| Opción | Efecto |
|---|---|
| (ninguna) | Valida, siembra `db-eval`, ejecuta las 2 corridas con los 4 scorers e imprime el resumen |
| `--skip-judge` | Solo los 3 scorers deterministas; `judge_model = "skipped"`; 0 llamadas al juez |
| `--audit [RUTA]` | No ejecuta corridas: calcula la concordancia del juez con la auditoría humana (por defecto `evals/datasets/triage_human_audit.json`) |

**Variables de entorno**

| Variable | Obligatoria | Por defecto |
|---|---|---|
| `GEMINI_API_KEY` | Sí (salvo `--audit`) | — |
| `EVAL_DATABASE_URL` | Sí (salvo `--audit`) | — |
| `MLFLOW_TRACKING_URI` | No | `http://localhost:5000` |
| `GEMINI_JUDGE_MODEL` | No | `gemini-2.5-flash` |
| `GEMINI_MODEL` | No | `gemini-2.5-flash` (modelo del agente) |
| `DATABASE_URL` | No | Se usa solo para la guarda que rechaza que `EVAL_DATABASE_URL` sea la base operativa |

**Códigos de salida y mensajes (stderr)**

| Situación | Código | Mensaje contiene |
|---|---|---|
| Éxito | 0 | Resumen comparativo en stdout |
| Dataset inválido | 1 | `case_id` y campo inválido |
| Faltan variables | 1 | `Faltan variables de entorno: ...` |
| `EVAL_DATABASE_URL` apunta a `db` | 1 | `insegura` |
| MLflow no responde | 1 | `docker compose --profile eval up -d mlflow` |
| `db-eval` no responde | 1 | `docker compose --profile eval up -d db-eval` |

En todos los casos de código 1 no se abre ninguna corrida.

**Salida en stdout (éxito)**: una tabla `métrica × corrida` con `severity_exact_match/mean`,
`team_exact_match/mean`, `domain_contract_and_strategy/mean`, `triage_rationale_quality/mean`
(salvo `--skip-judge`) y `heuristic_fallback_count`; después, la concordancia de la última
auditoría completa o "sin auditoría humana".

## 2. Funciones de `evals/run_triage_eval.py`

| Función | Contrato |
|---|---|
| `load_triage_dataset(path=DATASET_PATH) -> list[dict]` | Valida según research.md Decisión 6; `ValueError` con `case_id` + campo |
| `make_predict_fn(classifier: TriageClassifierPort, corpus: Mapping[str, SeedRecord], counter: Counter) -> Callable[..., dict]` | `predict_fn(incident_id, raw_text) -> dict` decorada con `@mlflow.trace(name="triage_incident")` |
| `build_scorers(skip_judge: bool) -> list` | 3 deterministas + juez salvo `skip_judge` |
| `run_evaluation(run_name, classifier, params, data, scorers, corpus) -> dict[str, float]` | Abre una corrida, registra parámetros, evalúa y registra `heuristic_fallback_count` |
| `compute_judge_agreement(judge: Mapping[tuple[str, str], str], human: Mapping[tuple[str, str], str \| None]) -> AgreementReport` | Pura; claves `(run_name, case_id)` |
| `main(argv=None) -> int` | Orden y códigos de la sección 1 |

Constantes: `EXPERIMENT_NAME = "incidentops-triage-evals"`, `RUN_BASELINE =
"triage_rules_baseline"`, `RUN_AGENT = "triage_langgraph_agent"`, `DATASET_PATH`,
`AUDIT_PATH`, `DEFAULT_TRACKING_URI = "http://localhost:5000"`, `AGREEMENT_THRESHOLD = 16`.

## 3. Scorers de `evals/scorers/triage_scorers.py`

```python
@scorer
def severity_exact_match(outputs: dict, expectations: dict) -> Feedback: ...
@scorer
def team_exact_match(outputs: dict, expectations: dict) -> Feedback: ...
@scorer
def domain_contract_and_strategy(outputs: dict, expectations: dict) -> Feedback: ...
def build_triage_rationale_judge(judge_model: Optional[str] = None): ...
```

- Los deterministas devuelven `Feedback(value="yes" | "no", rationale=str)`; un campo ausente en
  `outputs` produce `"no"` con el nombre del campo, nunca una excepción.
- `domain_contract_and_strategy` usa `get_args(SeverityLevel)` y `get_args(TeamName)` del dominio.
- `build_triage_rationale_judge` llama a `make_judge(name="triage_rationale_quality",
  instructions=..., model=f"gemini:/{model_name}", feedback_value_type=Literal["yes", "no"],
  generate_rationale_first=True)` y fija `aggregations = ["mean"]`; no realiza llamadas de red al
  construirse.
- Constantes: `DEFAULT_JUDGE_MODEL = "gemini-2.5-flash"`, `EXPECTED_AGENT_STRATEGY =
  "langgraph_agent"`, `STRATEGY_BASELINE = "heuristic_baseline"`, `STRATEGY_FALLBACK =
  "heuristic_fallback"`.

## 4. Trazabilidad escenario → prueba (`tests/test_week4_triage_evals.py`)

| Escenario | Prueba |
|---|---|
| 1 | `test_bdd_ambos_motores_se_evaluan_sobre_el_mismo_conjunto` |
| 2 | `test_bdd_severidad_y_equipo_se_puntuan_contra_lo_esperado` |
| 3 | `test_bdd_metricas_deterministas_reproducibles` |
| 4 | `test_bdd_respuesta_fuera_de_contrato_se_penaliza` |
| 5 | `test_bdd_caso_no_resuelto_por_el_agente_no_cumple_estrategia` |
| 6 | `test_bdd_juez_califica_con_el_modelo_configurado` |
| 7 | `test_bdd_evaluacion_solo_determinista_con_skip_judge` |
| 8 | `test_bdd_concordancia_del_juez_con_el_juicio_humano` |
| 9 | `test_bdd_rechaza_ejecutar_contra_la_base_operativa` |
| 10 | `test_bdd_entorno_de_evaluacion_no_disponible` |
| 11 | `test_bdd_falta_la_credencial_del_proveedor` |
| 12 | `test_bdd_conjunto_de_referencia_valido_y_con_cobertura` |
| 13 | `test_bdd_juez_se_construye_sin_conexion` |
