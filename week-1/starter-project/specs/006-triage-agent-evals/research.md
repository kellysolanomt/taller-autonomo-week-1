# Research: Evaluación comparativa del agente de triaje

Todas las incógnitas del Contexto Técnico quedaron resueltas; no hay `NEEDS CLARIFICATION`.

## Decisión 1: valor de los scorers deterministas

- **Decision**: los tres `@scorer` devuelven `Feedback(value="yes" | "no", rationale=...)`.
- **Rationale**: es la convención de `evals/scorers/dedup_scorers.py`; MLflow 3 agrega `yes`/`no`
  como 1/0 y publica `<scorer>/mean`, con lo que la tabla comparativa y `evals/inspect_eval.py`
  funcionan sin cambios. Cumple FR-005 ("1/0 o verdadero/falso") y unifica la escala con el juez.
- **Alternatives considered**: `bool` o `int` crudos (MLflow también los agrega, pero perderían
  la explicación por caso que exigen FR-006 y el Escenario 4); `Feedback` numérico (inconsistente
  con el juez `yes`/`no`).

## Decisión 2: qué ve el juez

- **Decision**: la plantilla de `make_judge` solo interpola `{{ inputs }}` y `{{ outputs }}`;
  nunca `{{ expectations }}`. `feedback_value_type=Literal["yes", "no"]`,
  `generate_rationale_first=True`, `model=f"gemini:/{model_name}"` con
  `model_name = judge_model or GEMINI_JUDGE_MODEL or "gemini-2.5-flash"`, y
  `judge.aggregations = ["mean"]` (sin esto `evaluate` no agrega el juez, igual que en dedup).
- **Rationale**: FR-008 prohíbe que el juez considere la clasificación esperada; la exactitud ya
  la miden los deterministas. Las instrucciones exigen las tres condiciones (fundamentado solo en
  el reporte y los similares recuperados, sin alucinaciones, coherente con severidad/equipo según
  síntoma + alcance y sin palabras de urgencia).
- **Alternatives considered**: pasar `expectations` como en el juez de duplicados (contradice
  FR-008); escala 1–5 (rompe la comparación 1:1 con la auditoría humana `yes`/`no`).

## Decisión 3: contexto de los incidentes similares para el juez

- **Decision**: el `predict_fn` añade a `outputs` la clave `similar_incidents`:
  `[{incident_id, title, raw_text}]` para cada id de `similar_incident_ids`, resuelta con
  `load_seed_corpus()` de `evals/seed_corpus.py` (los mismos 8 incidentes sembrados en `db-eval`).
  Un id desconocido se incluye con `raw_text = "(no disponible en el corpus canónico)"`.
- **Rationale**: `TriageResult` solo trae ids y `Incident` no guarda `raw_text`; sin el texto, el
  juez no puede comprobar el criterio "fundamentado en los similares recuperados". Resolverlo
  desde el fixture es determinista, offline y no toca `src/`.
- **Alternatives considered**: consultar `db-eval` por id (no hay `raw_text` en la tabla
  `incidents`); cambiar `TriageResult` en `src/` (prohibido por FR-004a).

## Decisión 4: conteo de respaldos (FR-007)

- **Decision**: el `predict_fn` de cada corrida acumula un `Counter` de `strategy`; tras
  `mlflow.genai.evaluate` se registran `mlflow.log_metric("heuristic_fallback_count", n)` y el
  desglose de estrategias en el resumen impreso.
- **Rationale**: no requiere leer trazas ni assessments; queda en la corrida y en la consola.
- **Alternatives considered**: derivarlo de `domain_contract_and_strategy/mean` (mezcla fallas de
  literal con fallas de estrategia).

## Decisión 5: orden de validaciones y "sin corridas parciales" (FR-012, Escenarios 9–11)

- **Decision**: `main()` falla con código 1 y mensaje accionable en este orden, **antes** de
  abrir ninguna corrida:
  1. cargar y validar `triage_golden.json` (FR-003, Escenario 12);
  2. variables obligatorias `GEMINI_API_KEY` y `EVAL_DATABASE_URL` (Escenario 11);
  3. `resolve_eval_database_url()` → `UnsafeEvalDatabaseError` si apunta a la base operativa
     (Escenario 9);
  4. `mlflow.set_tracking_uri(MLFLOW_TRACKING_URI or "http://localhost:5000")` +
     `mlflow.set_experiment(...)`, capturando `MlflowException` y errores de conexión con el
     mensaje `docker compose --profile eval up -d mlflow` (Escenario 10);
  5. `prepare_eval_environment()`, capturando `psycopg.OperationalError` con el mensaje
     `docker compose --profile eval up -d db-eval` (Escenario 10).
  Solo entonces se abren las dos corridas.
- **Rationale**: los pasos 1–3 no tienen efectos; el 4 solo crea el experimento si no existe; el
  5 únicamente escribe en `db-eval` tras pasar la guarda de seguridad. Ninguno registra corridas.
- **Alternatives considered**: el orden de `run_dedup_eval.py` (fija el experimento antes de
  validar la base y no captura la caída de MLflow).

## Decisión 6: validación del Golden Dataset

- **Decision**: `load_triage_dataset(path)` lanza `ValueError` con el `case_id` y el campo si:
  no hay exactamente 10 casos; faltan claves; hay `case_id` o `inputs.incident_id` repetidos;
  `severity` ∉ `P0…P3` o `recommended_team` ∉ los 4 equipos; `expected_agent_strategy` ≠
  `"langgraph_agent"`; falta cobertura de alguna severidad o equipo; o un caso cuyo
  `source_incident_id` pertenece a `CANONICAL_INCIDENT_IDS` no usa ese id como
  `inputs.incident_id` (clarificación 2). Devuelve `[{"inputs", "expectations"}]` con solo las
  claves que acepta `predict_fn(**inputs)`.
- **Rationale**: los catálogos salen de `typing.get_args(SeverityLevel)` / `get_args(TeamName)`
  de `src/domain/models.py`, así el dataset no puede desalinearse del dominio.
- **Alternatives considered**: JSON Schema externo (sin dependencia disponible y no cubre las
  reglas cruzadas de cobertura e identificador).

## Decisión 7: construcción de los clasificadores

- **Decision**: línea base `RuleBasedTriageClassifier(strategy="heuristic_baseline")`; agente
  `LangGraphTriageAgent(semantic_search=PgVectorIncidentSemanticStore(dsn=eval_dsn),
  fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback"))`.
- **Rationale**: es exactamente el cableado de `factory.create_triage_classifier`, pero con el
  almacén de `db-eval` explícito. El constructor real usa `strategy`, no `strategy_name`
  (clarificación 6).
- **Alternatives considered**: `create_triage_classifier(eval_dsn, store)` (equivalente, pero
  oculta en la corrida qué se está construyendo; se descarta por legibilidad de parámetros).

## Decisión 8: auditoría humana y concordancia (FR-009, Escenario 8)

- **Decision**: archivo opcional `evals/datasets/triage_human_audit.json` con los `run_id` de
  la ejecución auditada y 20 etiquetas `{run_name, case_id, human: "yes"|"no"|null}`. El runner
  acepta `--audit [RUTA]`: lee los veredictos del juez de esas corridas con
  `evals.inspect_eval.collect_run_report` y llama a la función pura
  `compute_judge_agreement(judge, human) -> AgreementReport` (porcentaje, aciertos, pendientes,
  `trusted = aciertos >= 16`). Sin archivo → "sin auditoría humana"; con etiquetas `null` → lista
  de pendientes, sin porcentaje.
- **Rationale**: las justificaciones cambian en cada ejecución, así que las etiquetas deben
  apuntar a corridas concretas (clarificación 3). La función pura se prueba offline.
- **Alternatives considered**: guardar la etiqueta humana en el Golden Dataset (no puede
  calificar texto generado después); anotar en la UI de MLflow (no versionable en git).

## Decisión 9: textos de los casos

- **Decision**: `TRIAGE-01`…`TRIAGE-07` copian literalmente `raw_text` de
  `data/sample_incidents.json`; `TRIAGE-09` usa el texto del Caso 5 de Semana 3 registrado en
  `TRIAGE_AGENT_LOG.md` ("Sigue fallando el cobro en carrito para clientes retail, mismo síntoma
  en checkout."); `TRIAGE-08` reconstruye el Caso 2 ("checkout con tarjeta caído, facturación
  caída, sin 502") y `TRIAGE-10` es nuevo.
- **Hallazgo**: con esos textos el motor por reglas hoy da `TRIAGE-08` → P0 / Backend-Core
  (acierta, igual que en Semana 3), `TRIAGE-09` → P3 / Backend-Core (falla severidad) y
  `TRIAGE-10` → P2 / Backend-Core (falla severidad y equipo). La diferencia esperada entre motores
  se concentra en `TRIAGE-09` y `TRIAGE-10`.

## Decisión 10: estrategia de pruebas offline

- **Decision**: `tests/test_week4_triage_evals.py` reutiliza los patrones de
  `tests/test_week4_dedup_evals.py`: fixture `no_network` (bloquea `socket`), URLs `EVAL_URL` /
  `OPERATIONAL_URL`, y `monkeypatch` sobre los nombres importados en `evals.run_triage_eval`
  (`prepare_eval_environment`, `PgVectorIncidentSemanticStore`, `LangGraphTriageAgent`,
  `mlflow.set_experiment`, `mlflow.start_run`, `mlflow.genai.evaluate`, `mlflow.log_*`) con dobles
  que registran llamadas. El Escenario 1 compara un hash SHA-256 de todos los archivos de `src/`
  antes y después de `main()`.
- **Rationale**: prueba el contrato observable (código de salida, corridas abiertas, parámetros,
  métricas) sin servidor ni contenedores; cumple NFR-002 y NFR-003.
- **Alternatives considered**: servidor MLflow local en `tmp_path` con `file:` store (más lento y
  acoplado a la versión; no es necesario para verificar el contrato).
