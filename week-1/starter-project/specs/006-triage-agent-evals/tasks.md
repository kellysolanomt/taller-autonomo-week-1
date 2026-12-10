# Tareas: Evaluación comparativa del agente de triaje frente al motor por reglas

**Entrada**: `specs/006-triage-agent-evals/` (plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md)

**Pruebas**: incluidas (Constitución V y VII; spec NFR-002/NFR-003; plan:
`tests/test_week4_triage_evals.py`, 100 % offline, una función `test_bdd_*` por escenario según
`contracts/triage-eval-contract.md` §4).

**Formato**: `- [ ] T### [P?] [US?] Descripción con ruta`. `[P]` = paralelizable (archivos
distintos, sin dependencias pendientes).

Ejecutar todo desde `week-1/starter-project`. Antes de cerrar cada fase: `uv run pytest -v` y
`uv run ruff check src/`. **Ninguna tarea modifica archivos de `src/`** (FR-004a).

## Fase 1: Preparación

- [X] T001 Ejecutar `uv sync`, `uv run pytest -v` y `uv run ruff check src/` y anotar la línea base verde; confirmar con `uv run python -c "import mlflow; print(mlflow.__version__)"` que MLflow es >= 3.14 (research.md, Decisión 1).
- [X] T002 [P] Crear `tests/test_week4_triage_evals.py` con el docstring de módulo (offline: sin Gemini, Docker ni servidor MLflow) y los dobles y fixtures reutilizables: fixture `no_network` (bloquea `socket.socket.connect`, `connect_ex` y `socket.create_connection`, como en `tests/test_week4_dedup_evals.py`); constantes `EVAL_URL` y `OPERATIONAL_URL`; `FakeClassifier` (implementa `classify(incident_id, raw_text) -> TriageResult` devolviendo resultados configurables por `incident_id` y registrando llamadas); `FakeMlflow` (registra `set_tracking_uri`, `set_experiment`, `start_run(run_name=...)`, `log_params`, `log_metric`; expone `trace(name=...)` que devuelve la función sin cambios, y una `evaluate(data, predict_fn, scorers)` que llama `predict_fn(**inputs)` y aplica cada scorer determinista para devolver un objeto con `.metrics`), sustituyendo `evals.run_triage_eval.mlflow` por el doble antes de llamar a `make_predict_fn`; una fixture `autouse` que controla `GEMINI_JUDGE_MODEL` y `DATABASE_URL` (implementación: no se fija `MLFLOW_TRACKING_URI`, porque no evita el `mlruns/` vacío que deja la cola asíncrona de trazas de MLflow al cerrar; ver T036); y un helper `src_tree_digest()` que calcula SHA-256 de todos los archivos de `src/` (research.md, Decisión 10).

## Fase 2: Fundacional (bloquea las historias)

- [X] T003 Crear `evals/datasets/triage_golden.json` con los 10 casos de la tabla de `data-model.md` §1, rellenando `Caso de referencia.case_id`, `Caso de referencia.category`, `Caso de referencia.source`, `Caso de referencia.source_incident_id`, `Caso de referencia.inputs.incident_id`, `Caso de referencia.inputs.raw_text`, `Caso de referencia.expectations.severity`, `Caso de referencia.expectations.recommended_team`, `Caso de referencia.expectations.expected_agent_strategy` y `Caso de referencia.expectations.notes`. Para `TRIAGE-01`…`TRIAGE-07`, `raw_text` es copia literal de `data/sample_incidents.json`; `TRIAGE-08`…`TRIAGE-10` usan los textos de research.md, Decisión 9. Guardar en UTF-8 con `ensure_ascii=False`.
- [X] T004 Crear `evals/scorers/triage_scorers.py` con el docstring de módulo, las constantes `DEFAULT_JUDGE_MODEL`, `EXPECTED_AGENT_STRATEGY`, `STRATEGY_BASELINE` y `STRATEGY_FALLBACK` (`contracts/triage-eval-contract.md` §3), y los catálogos `VALID_SEVERITIES = get_args(SeverityLevel)` y `VALID_TEAMS = get_args(TeamName)` importados de `src/domain/models.py`.
- [X] T005 Implementar en `evals/scorers/triage_scorers.py` los `@scorer` `severity_exact_match` y `team_exact_match`: comparan `Salida evaluada.severity` con `Caso de referencia.expectations.severity` y `Salida evaluada.recommended_team` con `Caso de referencia.expectations.recommended_team` (`data-model.md` §1 y §3); devuelven `Feedback(value="yes"|"no", rationale=...)` según `data-model.md` → `Feedback por caso`; un campo ausente da `"no"` y nombra el campo, sin excepción.
- [X] T006 Implementar en `evals/scorers/triage_scorers.py` el `@scorer` `domain_contract_and_strategy`: `"yes"` solo si `Salida evaluada.severity` ∈ `VALID_SEVERITIES`, `Salida evaluada.recommended_team` ∈ `VALID_TEAMS` y `Salida evaluada.strategy` == `Caso de referencia.expectations.expected_agent_strategy`; la explicación enumera cada problema y distingue `heuristic_baseline` de `heuristic_fallback` (spec FR-006).
- [X] T007 Implementar `load_triage_dataset(path=DATASET_PATH)` en el nuevo `evals/run_triage_eval.py` (docstring de módulo, constantes de `contracts/triage-eval-contract.md` §2) con todas las validaciones de research.md, Decisión 6: exactamente 10 casos, claves obligatorias, `Caso de referencia.case_id` y `Caso de referencia.inputs.incident_id` únicos, literales de `Caso de referencia.expectations.severity` y `Caso de referencia.expectations.recommended_team` válidos, `Caso de referencia.expectations.expected_agent_strategy` == `"langgraph_agent"`, cobertura de 4 severidades y 4 equipos, y `Caso de referencia.inputs.incident_id` == `Caso de referencia.source_incident_id` cuando este está en `CANONICAL_INCIDENT_IDS`. Lanza `ValueError` con `case_id` y campo; devuelve `[{"inputs": {incident_id, raw_text}, "expectations": {...}}]` (`data-model.md` §2).
- [X] T008 Exportar los 3 scorers deterministas de triaje en `evals/scorers/__init__.py` junto a los de duplicados (añadir a `__all__`; `build_triage_rationale_judge` se exporta en T029).

**Punto de control**: `uv run python -c "from evals.run_triage_eval import load_triage_dataset; print(len(load_triage_dataset()))"` imprime `10`.

## Fase 3: Historia 1 — Comparar el agente con el motor por reglas sobre los mismos casos (P1) 🎯 MVP

**Meta**: una sola ejecución registra `triage_rules_baseline` y `triage_langgraph_agent` sobre los mismos 10 casos y muestra la exactitud de severidad y de equipo lado a lado.

**Prueba independiente**: con `FakeMlflow`, `FakeClassifier` y `prepare_eval_environment` simulado, `main(["--skip-judge"])` devuelve 0, abre las dos corridas con los mismos 10 casos y no cambia el hash de `src/`.

### Pruebas (escribir primero, deben fallar)

- [X] T009 [P] [US1] `test_bdd_conjunto_de_referencia_valido_y_con_cobertura` (Escenario 12) en `tests/test_week4_triage_evals.py`: `load_triage_dataset()` devuelve 10 casos `TRIAGE-01`…`TRIAGE-10` con todas las claves y cobertura P0–P3 y 4 equipos; una copia en `tmp_path` con `severity` `"P4"` en un caso lanza `ValueError` que nombra ese `case_id` y `severity`.
- [X] T010 [P] [US1] `test_bdd_severidad_y_equipo_se_puntuan_contra_lo_esperado` (Escenario 2) en el mismo archivo: para las expectativas de `TRIAGE-02`, salida P1 / Backend-Core → `severity_exact_match` y `team_exact_match` = `"no"`; salida P2 / Security-IAM → ambos `"yes"`.
- [X] T011 [P] [US1] `test_bdd_metricas_deterministas_reproducibles` (Escenario 3) en el mismo archivo: clasificar dos veces los 10 casos con `RuleBasedTriageClassifier(strategy="heuristic_baseline")` real y aplicar los 3 scorers deterministas; los valores por caso son idénticos en ambas pasadas.
- [X] T012 [US1] `test_bdd_ambos_motores_se_evaluan_sobre_el_mismo_conjunto` (Escenario 1) en el mismo archivo: con `monkeypatch` de `prepare_eval_environment`, `PgVectorIncidentSemanticStore`, `LangGraphTriageAgent` y `mlflow` en `evals.run_triage_eval` (dobles de T002) y las variables `GEMINI_API_KEY`/`EVAL_DATABASE_URL` fijadas, `main(["--skip-judge"])` devuelve 0; `set_experiment("incidentops-triage-evals")`; se abren exactamente `triage_rules_baseline` y `triage_langgraph_agent`, cada una evaluada sobre los mismos 10 `incident_id`; el resumen impreso contiene las 3 métricas deterministas; `prepare_eval_environment` se llamó una vez; `src_tree_digest()` igual antes y después.

### Implementación

- [X] T013 [US1] Implementar `make_predict_fn(classifier, corpus, counter)` en `evals/run_triage_eval.py`: función `predict_fn(incident_id, raw_text) -> dict` decorada con `@mlflow.trace(name="triage_incident")` que devuelve `dataclasses.asdict(classifier.classify(...))` (`data-model.md` → `Salida evaluada`) y suma `Salida evaluada.strategy` al `Counter`.
- [X] T014 [US1] Implementar `build_scorers(skip_judge)` y `run_evaluation(run_name, classifier, params, data, scorers, corpus)` en `evals/run_triage_eval.py`: abre `mlflow.start_run(run_name=...)`, registra los parámetros de `data-model.md` → `Corrida de evaluación` (`dataset`, `dataset_sha256`, `n_cases`, `corpus_size`, `classifier`, `classifier_strategy`, `judge_model` y, solo en el agente, `gemini_model`), llama `mlflow.genai.evaluate(data=..., predict_fn=..., scorers=...)` y devuelve `dict(result.metrics)`.
- [X] T015 [US1] Implementar el camino feliz de `main(argv)` en `evals/run_triage_eval.py`: `argparse` con `--skip-judge`; `load_triage_dataset()`; `mlflow.set_tracking_uri(MLFLOW_TRACKING_URI or DEFAULT_TRACKING_URI)` y `set_experiment(EXPERIMENT_NAME)`; `eval_dsn = resolve_eval_database_url()`; `seeded = prepare_eval_environment()`; `corpus = {r.incident.incident_id: r for r in load_seed_corpus()}`; corrida `triage_rules_baseline` con `RuleBasedTriageClassifier(strategy="heuristic_baseline")` y corrida `triage_langgraph_agent` con `LangGraphTriageAgent(semantic_search=PgVectorIncidentSemanticStore(dsn=eval_dsn), fallback=RuleBasedTriageClassifier(strategy="heuristic_fallback"))` (research.md, Decisión 7); cerrar el store en `finally`; `if __name__ == "__main__": raise SystemExit(main())`.
- [X] T016 [US1] Implementar `_print_comparison(metrics_by_run)` en `evals/run_triage_eval.py` (tabla `métrica × corrida` como en `evals/run_dedup_eval.py`) y llamarla al final de `main`, con `—` para métricas ausentes.

**Punto de control**: T009–T012 en verde; `uv run pytest -v` y `uv run ruff check src/` en verde.

## Fase 4: Historia 2 — Detectar violaciones de contrato y respaldos encubiertos (P1)

**Meta**: cada respuesta fuera de catálogo o no resuelta por el agente queda marcada, y la corrida del agente informa cuántos casos usaron el respaldo.

**Prueba independiente**: aplicar `domain_contract_and_strategy` a salidas controladas y ejecutar `run_evaluation` con un `FakeClassifier` que devuelve `heuristic_fallback` en 2 casos.

### Pruebas (escribir primero, deben fallar)

- [X] T017 [P] [US2] `test_bdd_respuesta_fuera_de_contrato_se_penaliza` (Escenario 4) en `tests/test_week4_triage_evals.py`: con las expectativas de `TRIAGE-01`, salida con `recommended_team` `"Frontend-Web"` → `"no"`; con `severity` `"P4"` → `"no"`; con P0 / Backend-Core / `langgraph_agent` → `"yes"`.
- [X] T018 [P] [US2] `test_bdd_caso_no_resuelto_por_el_agente_no_cumple_estrategia` (Escenario 5) en el mismo archivo: salida con `strategy` `heuristic_fallback` → `"no"` y la explicación menciona el respaldo; `run_evaluation` con `FakeMlflow` y un `FakeClassifier` que devuelve `heuristic_fallback` en 2 de 10 casos registra `heuristic_fallback_count = 2`; las salidas de la línea base (`heuristic_baseline`) dan `"no"` en los 10 casos y la explicación nombra `heuristic_baseline`.

### Implementación

- [X] T019 [US2] En `run_evaluation` de `evals/run_triage_eval.py`, tras `evaluate`, registrar `mlflow.log_metric("heuristic_fallback_count", counter["heuristic_fallback"])`, añadirla a las métricas devueltas y mostrar el desglose de estrategias en el resumen (research.md, Decisión 4; spec FR-007).
- [X] T020 [P] [US2] Revisar `domain_contract_and_strategy` en `evals/scorers/triage_scorers.py` para que el `rationale` distinga explícitamente "línea base heurística" (`heuristic_baseline`), "degradación silenciosa" (`heuristic_fallback`) y "literal fuera de dominio", tal como verifican T017–T018.

**Punto de control**: T017–T018 en verde.

## Fase 5: Historia 4 — Evaluar sin poner en riesgo la operación (P1)

**Meta**: la evaluación se niega a usar la base operativa y falla con un mensaje accionable, sin corridas, si falta una credencial o un servicio.

**Prueba independiente**: ejecutar `main` con la URL operativa, sin `GEMINI_API_KEY` o con MLflow/`db-eval` simulados caídos; verificar código 1, mensaje y cero `start_run`.

### Pruebas (escribir primero, deben fallar)

- [X] T021 [P] [US4] `test_bdd_rechaza_ejecutar_contra_la_base_operativa` (Escenario 9) en `tests/test_week4_triage_evals.py`: `EVAL_DATABASE_URL=OPERATIONAL_URL` con la guarda real de `evals/seed_corpus.py`; `main(["--skip-judge"])` devuelve 1, stderr contiene "insegura", `prepare_eval_environment` y `start_run` nunca se llaman.
- [X] T022 [P] [US4] `test_bdd_entorno_de_evaluacion_no_disponible` (Escenario 10) en el mismo archivo: dos casos — `set_experiment` lanza `MlflowException` (stderr menciona `--profile eval up -d mlflow`) y `prepare_eval_environment` lanza `psycopg.OperationalError` (stderr menciona `--profile eval up -d db-eval`); ambos devuelven 1 sin `start_run`.
- [X] T023 [P] [US4] `test_bdd_falta_la_credencial_del_proveedor` (Escenario 11) en el mismo archivo: sin `GEMINI_API_KEY`, `main([])` devuelve 1, stderr lista `GEMINI_API_KEY`, y ningún clasificador se instancia ni se llama.

### Implementación

- [X] T024 [US4] Reordenar `main` en `evals/run_triage_eval.py` según research.md, Decisión 5: dataset → variables obligatorias (`Faltan variables de entorno: ...`) → `resolve_eval_database_url()` con `UnsafeEvalDatabaseError` → conexión MLflow con `MlflowException`/`OSError`/`requests.exceptions.ConnectionError` → `prepare_eval_environment()` con `psycopg.OperationalError`; cada falla imprime en `sys.stderr` el mensaje de `contracts/triage-eval-contract.md` §1 y devuelve 1 antes de abrir corridas. `ValueError` del dataset también devuelve 1.

**Punto de control**: T021–T023 en verde; las pruebas de las Fases 3–4 siguen en verde.

## Fase 6: Historia 3 — Calificar la justificación técnica con un juez confiable (P2)

**Meta**: el juez `triage_rationale_quality` califica cada justificación con el modelo configurado, `--skip-judge` lo omite y la concordancia con la auditoría humana se informa.

**Prueba independiente**: construir el juez con sockets bloqueados; ejecutar `main(["--skip-judge"])` y `compute_judge_agreement` con datos armados a mano.

### Pruebas (escribir primero, deben fallar)

- [X] T025 [P] [US3] `test_bdd_juez_se_construye_sin_conexion` (Escenario 13) en `tests/test_week4_triage_evals.py` con la fixture `no_network`: con `GEMINI_JUDGE_MODEL=gemini-x-test` el juez tiene `name == "triage_rationale_quality"` y modelo `gemini:/gemini-x-test`; con argumento `"gemini-otro"` gana el argumento; sin variable ni argumento usa `gemini:/gemini-2.5-flash`; construirlo no abre sockets.
- [X] T026 [P] [US3] `test_bdd_juez_califica_con_el_modelo_configurado` (Escenario 6) en el mismo archivo, sin llamar al LLM: `build_scorers(skip_judge=False)` incluye el juez; las instrucciones contienen `{{ inputs }}` y `{{ outputs }}` pero no `{{ expectations }}`, y mencionan los criterios de fundamento, alucinación y palabras de urgencia; `predict_fn` añade `similar_incidents` con `title` y `raw_text` para cada id de `similar_incident_ids`; con `FakeMlflow`, `main([])` registra `judge_model = gemini:/gemini-2.5-flash` en ambas corridas.
- [X] T027 [P] [US3] `test_bdd_evaluacion_solo_determinista_con_skip_judge` (Escenario 7) en el mismo archivo: `main(["--skip-judge"])` registra `judge_model = "skipped"`, `build_scorers(True)` no incluye el juez y `make_judge` nunca se llama.
- [X] T028 [P] [US3] `test_bdd_concordancia_del_juez_con_el_juicio_humano` (Escenario 8) en el mismo archivo: `compute_judge_agreement` con 20 pares → 17 coincidencias da `agreement == 0.85` y `trusted is True`; 15 coincidencias → `trusted is False` y el informe impreso contiene la advertencia; con una etiqueta `null` no hay porcentaje y `pending` lista ese `run_name/case_id`; y `main([])` con `FakeMlflow` y sin archivo de auditoría imprime «sin auditoría humana».

### Implementación

- [X] T029 [US3] Implementar `build_triage_rationale_judge(judge_model=None)` en `evals/scorers/triage_scorers.py` según `contracts/triage-eval-contract.md` §3 y research.md, Decisión 2: `_JUDGE_INSTRUCTIONS` en español con solo `{{ inputs }}` y `{{ outputs }}`, criterios (a) fundamento exclusivo en `inputs` y `outputs.similar_incidents`, (b) sin alucinaciones, (c) coherencia de severidad y equipo por síntoma + alcance sin palabras de urgencia; `make_judge(..., feedback_value_type=Literal["yes", "no"], generate_rationale_first=True)` y `judge.aggregations = ["mean"]`. Exportarlo en `evals/scorers/__init__.py`.
- [X] T030 [US3] Extender `make_predict_fn` en `evals/run_triage_eval.py` para añadir `Salida evaluada.similar_incidents` (`data-model.md` §3) desde el `corpus` de `load_seed_corpus()`, con el texto sustituto para ids desconocidos (research.md, Decisión 3); `build_scorers(False)` añade el juez y `judge_model` se registra como `gemini:/<modelo>`.
- [X] T031 [US3] Implementar `AgreementReport` y la función pura `compute_judge_agreement(judge, human)` en `evals/run_triage_eval.py` según `data-model.md` → `Auditoría humana` (`Auditoría humana.labels`, `Auditoría humana.runs`) y el informe de concordancia (umbral `AGREEMENT_THRESHOLD = 16`).
- [X] T032 [US3] Añadir `--audit [RUTA]` a `main` en `evals/run_triage_eval.py`: lee `evals/datasets/triage_human_audit.json` (o la ruta dada); sin archivo imprime "sin auditoría humana"; si existe, obtiene los veredictos del juez de los `run_id` de `Auditoría humana.runs` con `evals.inspect_eval.collect_run_report`, llama a `compute_judge_agreement` e imprime porcentaje, pendientes y la advertencia bajo 16/20; no exige `GEMINI_API_KEY` ni `EVAL_DATABASE_URL` y no abre corridas. Además, al terminar `main` sin `--skip-judge`, imprimir con la misma función la concordancia de la última auditoría completa, o «sin auditoría humana» si no existe el archivo (spec FR-009 y SC-005).
- [X] T033 [P] [US3] Crear la plantilla `evals/datasets/triage_human_audit.json` con `audited_at` y `runs` vacíos y las 20 entradas `Auditoría humana.labels` (10 `case_id` × 2 `run_name`) con `human: null`, lista para rellenar tras la primera ejecución con juez.

**Punto de control**: T025–T028 en verde; la suite completa en verde.

## Fase 7: Pulido y transversales

- [X] T034 [P] Añadir `severity`, `recommended_team` y `similar_incident_ids` a `_STRUCTURED_KEYS` en `evals/inspect_eval.py` para que el informe de `--experiment incidentops-triage-evals` muestre la salida de triaje (spec FR-010), sin romper `tests/test_week4_dedup_evals.py`.
- [X] T035 [P] Comprobar que `tests/test_week4_triage_evals.py` tiene exactamente 13 funciones `test_bdd_*`, una por escenario de la spec y con los nombres de `contracts/triage-eval-contract.md` §4, cada una con docstring Given/When/Then (spec NFR-003).
- [X] T036 Ejecutar `uv run pytest -v`, `uv run ruff check src/` y `git status --short src/` (sin cambios en `src/`), y comprobar que no aparece ningún `mlflow.db` en `week-1/starter-project/` (implementación: puede aparecer de forma intermitente un `mlruns/` vacío creado por la cola asíncrona de trazas de MLflow; queda en `.gitignore` y documentado en `AGENTS.md`); si hay entorno, seguir `specs/006-triage-agent-evals/quickstart.md` §3–§5 y guardar el informe en `evals/triage_report.md`.
- [X] T037 [P] Actualizar `AGENTS.md` con el comando `uv run --env-file .env python -m evals.run_triage_eval [--skip-judge] [--audit]`, las variables `MLFLOW_TRACKING_URI`, `EVAL_DATABASE_URL` y `GEMINI_JUDGE_MODEL`, y la nueva suite `tests/test_week4_triage_evals.py` en la sección de verificación.

## Dependencias y orden

- **Fase 1 → Fase 2 → historias.** T003 (dataset) bloquea T007; T004 bloquea T005–T006.
- **US1 (Fase 3)** depende de la Fase 2. Es el MVP.
- **US2 (Fase 4)** depende de T014 (`run_evaluation`) para T019; T017 y T020 solo dependen de T006.
- **US4 (Fase 5)** depende de T015 (existe `main`).
- **US3 (Fase 6)** depende de T013–T015; T031 y T028 son independientes del resto del runner.
- **Fase 7** al final; T034 y T037 pueden adelantarse.

```text
T001 → T002
T003 → T007 ─┐
T004 → T005, T006 ─┼→ T008 → US1 (T009–T016) ─┬→ US2 (T017–T020)
                   │                          ├→ US4 (T021–T024)
                   │                          └→ US3 (T025–T033)
                   └──────────────────────────────→ Pulido (T034–T037)
```

## Ejecución en paralelo

- **Fase 2**: T003 y T004 en paralelo (archivos distintos).
- **US1**: T009, T010 y T011 en paralelo (pruebas puras); T012 después de T002.
- **US2**: T017 y T018 en paralelo; T020 en paralelo con T019.
- **US4**: T021, T022 y T023 en paralelo.
- **US3**: T025–T028 en paralelo; T033 en paralelo con T029–T032.
- **Entre historias**: con US1 terminada, US2, US4 y las pruebas puras de US3 (T025, T028) pueden avanzar a la vez, coordinando ediciones de `evals/run_triage_eval.py` (T019, T024, T030–T032 tocan el mismo archivo y no son paralelas entre sí).

## Estrategia de implementación

1. **MVP (US1)**: Fases 1–3 con `--skip-judge`: comparación de exactitud de severidad y equipo entre ambos motores, reproducible y sin tocar `src/`.
2. **Incremento 2 (US2 + US4)**: métrica de contrato y estrategia, conteo de respaldos y guardas de seguridad. Desde aquí el arnés es seguro para ejecutarse contra el entorno real.
3. **Incremento 3 (US3)**: juez LLM, `--audit` y plantilla de auditoría humana.
4. **Cierre**: pulido, verificación completa y documentación operativa.
