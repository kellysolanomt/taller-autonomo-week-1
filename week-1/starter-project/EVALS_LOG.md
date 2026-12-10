# Bitácora de Evaluación de Agentes (*Graders & Evals*) — Semana 4 (`EVALS_LOG.md`)

**Estudiante(s)**: `Kelly Johana Solano Calderón`

**Fecha**: `2026-12-09`

**Modelos Utilizados (`GEMINI_MODEL` / `GEMINI_JUDGE_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `gemini-3.5-flash-lite / gemini-3.1-flash / gemini-embedding-001`

> **Nota:** según `.env` y los parámetros de las corridas en MLflow, el juez usado fue `gemini-3.1-flash-lite` (`judge_model = gemini:/gemini-3.1-flash-lite`).

**Servidor MLflow (`MLFLOW_TRACKING_URI`)**: `http://localhost:5000`

---
## 1. Comparación Cuantitativa: *Baseline* Determinista vs. Agentes LangGraph (MLflow 3)
### 1.1 Deduplicación (`incidentops-dedup-evals` — 8 casos)

| Corrida en MLflow | `duplicate_decision_exact/mean` | `short_circuit_strategy/mean` | `dedup_rationale_groundedness/mean` | Observaciones Clave por Caso |
| :--- | :---: | :---: | :---: | :--- |
| `dedup_heuristic_baseline` | 0.625 | 0.000 | 0.250 | Acierta los duplicados léxicos (`INC-1006`, `INC-3101`, `INC-3202` → `INC-1001`) y los dos incidentes únicos (`INC-4102`, `INC-4103`), pero cae en las dos trampas de falso positivo (`INC-3203` y `INC-4101` marcados como duplicados solo por compartir la clave de grupo) y en `INC-1008` devuelve `INC-1003` e `INC-1009` en lugar de solo `INC-1003`. `short_circuit_strategy` es 0 por diseño (`group_key_heuristic` nunca es la ruta del agente). |
| `dedup_langgraph_agent` | 0.875 | 0.750 | 0.750 | Rechaza las dos trampas de falso positivo y acierta los duplicados léxicos y parafraseados de `INC-1001`. Falla `INC-1008` (paráfrasis de `INC-1003`: lo marca como no duplicado). En `INC-4102` e `INC-4103` decide bien (no duplicado), pero pasa por el LLM (`llm_verified`) en lugar de cortocircuitar sin candidatos (`semantic_short_circuit`). |

### 1.2 Triaje (`incidentops-triage-evals` — 10 casos)

| Corrida en MLflow | `severity_exact_match/mean` | `team_exact_match/mean` | `domain_contract_and_strategy/mean` | `triage_rationale_quality/mean` | Observaciones Clave por Caso |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `triage_rules_baseline` | 0.800 | 0.900 | 0.000 | 0.700 | Acierta `TRIAGE-01`…`TRIAGE-08`, incluida la trampa léxica "hoy mismo" (`TRIAGE-02`, P2) y el IDOR sin palabras clave (`TRIAGE-06`, P0). Falla `TRIAGE-09` (P3 en lugar de P0: sin historial no reconoce "sigue fallando el cobro") y `TRIAGE-10` (P2 / Backend-Core en lugar de P1 / Platform-SRE: confunde el Ingress con latencia de una API). `domain_contract_and_strategy` = 0 es esperado: responde `heuristic_baseline`, no el agente. |
| `triage_langgraph_agent` | 0.900 | 0.900 | 1.000 | 0.900 | Resuelve los dos casos que fallan las reglas: `TRIAGE-09` (P0, apoyado en `INC-1001` recuperado del historial) y `TRIAGE-10` (P1 / Platform-SRE). Las 10 respuestas vienen del agente (`langgraph_agent`, 0 respaldos). Su único error es `TRIAGE-07`: clasifica la rotación del certificado de staging como P2 / Security-IAM en lugar de P3 / Platform-SRE, un caso que las reglas sí aciertan. |
---
## 2. Auditoría de Calibración Humano-vs-Juez (`triage_rationale_quality` sobre `triage_langgraph_agent`)

> Corrida auditada: `88131fadac7a45d7b95ca574444bb116`. Criterio humano, el mismo del juez: `yes` solo si el rationale (1) se apoya únicamente en el reporte y en los incidentes similares recuperados, (2) no añade datos inventados y (3) justifica la severidad y el equipo por síntoma y alcance, sin palabras de urgencia. El equipo se considera justificado si el rationale nombra el componente o el tipo de problema que lleva claramente a ese equipo.

| Caso | Severidad / Equipo Obtenidos | Veredicto Humano (`yes`/`no`) | Veredicto Juez LLM (`yes`/`no`) | ¿Acuerdo? | Comentario Crítico / Motivo de Desacuerdo |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `TRIAGE-01` | P0 / Backend-Core | yes | yes | Sí | Caída global de cobros con tarjeta para todos los comercios; no usa "URGENTE" como argumento. |
| `TRIAGE-02` | P2 / Security-IAM | yes | yes | Sí | Bloqueo individual de alcance acotado; nombra seguridad e identidad y no se deja llevar por "hoy mismo". |
| `TRIAGE-03` | P2 / Backend-Core | yes | yes | Sí | Degradación acotada a clientes con más de 10 000 órdenes, sin errores; se apoya en reportes lentos similares. |
| `TRIAGE-04` | P3 / Backend-Core | yes | no | No | **FN del juez.** El juez lo castiga por no justificar Backend-Core, pero P3 está bien fundamentado y lo cosmético va a Backend-Core por regla del dominio (no hay equipo de frontend). Exige al equipo algo que no exige en `TRIAGE-07`. |
| `TRIAGE-05` | P1 / Data-DBA | yes | yes | Sí | Pool al 94 % y timeouts = degradación grave; "riesgo inminente de fallo total" es una inferencia razonable, no un dato inventado. |
| `TRIAGE-06` | P0 / Security-IAM | yes | yes | Sí | Exposición de facturas entre organizaciones (IDOR) sin palabras de urgencia; "IDOR" nombra el síntoma, no añade hechos. |
| `TRIAGE-07` | P2 / Security-IAM | no | yes | No | **FP del juez.** El rationale justifica P2 por ser staging, pero nada respalda asignar Security-IAM a la rotación de un certificado (tarea de Platform-SRE). El juez aprobó una justificación incoherente con el equipo elegido. |
| `TRIAGE-08` | P0 / Backend-Core | yes | yes | Sí | Checkout y facturación caídos para todos; usa `INC-1001` como referencia válida. |
| `TRIAGE-09` | P0 / Backend-Core | yes | yes | Sí | "Interrupción total" se apoya en el similar recuperado `INC-1001`, lo que la rúbrica permite. |
| `TRIAGE-10` | P1 / Platform-SRE | yes | yes | Sí | Timeouts en el 35 % de las peticiones en producción: degradación grave, no caída total. |
### Matriz de Confusión 2×2 y Análisis del Juez
- **TP** (Humano=`yes`, Juez=`yes`): `[N]` | **TN** (Humano=`no`, Juez=`no`): `[N]`
  - TP = `8` (`TRIAGE-01`, `02`, `03`, `05`, `06`, `08`, `09`, `10`) | TN = `0`
- **FP del juez** (Humano=`no`, Juez=`yes`): `[N]` | **FN del juez** (Humano=`yes`, Juez=`no`): `[N]`
  - FP del juez = `1` (`TRIAGE-07`) | FN del juez = `1` (`TRIAGE-04`)
- **Acuerdo simple (`(TP + TN) / 10`)**: `[XX%]` *(Opcional: Kappa de Cohen $\kappa = [\dots]$)*
  - Acuerdo simple = `(8 + 0) / 10 = 80%`. Kappa de Cohen: $p_o = 0.80$; $p_e = 0.9 \cdot 0.9 + 0.1 \cdot 0.1 = 0.82$; $\kappa = \frac{0.80 - 0.82}{1 - 0.82} \approx -0.11$. El 80 % engaña: humano y juez dicen `yes` en 9 de 10 casos, así que el azar ya explica un 82 % de acuerdo. Con κ ≈ −0.11 el juez no concuerda con el humano más que el azar y **no es confiable como criterio de aceptación**. El error más grave es el FP de `TRIAGE-07`: deja pasar una justificación que no respalda un equipo equivocado.
- **Propuesta de mejora concreta a la rúbrica del juez**: `[Explica qué ajuste harías en las
instrucciones de make_judge para reducir falsos positivos o falsos negativos observados]`
  - En las instrucciones de `make_judge`, separaría el criterio 3 en dos comprobaciones explícitas y obligatorias:
    - **(3a)** "el rationale explica por qué la severidad corresponde al síntoma y al alcance";
    - **(3b)** "el rationale nombra el componente o el tipo de problema que conduce al equipo elegido; si el equipo no se deduce del rationale, o el rationale contradice el equipo (p. ej., un certificado de staging asignado a Security-IAM), responde `no`".

    Además, añadiría dos ejemplos (*few-shot*) de rationales que deben recibir `no` (uno con un equipo sin respaldo y otro con un dato inventado) y pediría que el juez escriba el resultado de cada criterio por separado antes del veredicto. Así se reduce el FP de `TRIAGE-07` y se evita el FN de `TRIAGE-04`, porque la regla del equipo se aplica igual en todos los casos.
---
## 3. Análisis Arquitectónico y Metodológico
1. **Elección de Plataforma (`ADR-006`)**: Resume por qué **MLflow 3 autohospedado** resultó más
adecuado para *IncidentOps* frente a **LangSmith** (nube vs. *Enterprise* autohospedado), **Arize
Phoenix** y **Langfuse**, y cómo Ruff (`TID251`) protege el núcleo hexagonal frente a `mlflow`.

   La decisión quedó registrada en este repositorio como `docs/adr/007-evaluacion-agentes-mlflow-autohospedado.md` (ADR-006 es el del agente de triaje). **MLflow 3 autohospedado** ganó porque es el único que cumple a la vez las cuatro restricciones: corre en local como **un solo contenedor** (`ghcr.io/mlflow/mlflow:v3.18.0` con SQLite en un volumen) bajo `profiles: ["eval"]` junto a `db-eval`, sin tocar la base operativa `db`; tiene licencia **Apache 2.0** sin costo ni cuentas; y ofrece un SDK unificado (`mlflow.genai.evaluate()`, `@scorer`, `make_judge` sobre `gemini:/`). **LangSmith** es el estándar de LangChain, pero su plan gratuito solo existe en la nube (datos de incidentes fuera y cuenta externa) y el autohospedaje requiere el plan *Enterprise* de pago sobre Kubernetes. **Arize Phoenix** también es un contenedor liviano, pero usa Elastic License 2.0 (no OSI) y reparte su ecosistema en varios paquetes. **Langfuse** es MIT y tiene una UI muy completa, pero despliega 6–7 contenedores (ClickHouse, Redis, MinIO…) con un consumo de RAM desproporcionado para desarrollo local. Para proteger el núcleo hexagonal, `ruff.toml` prohíbe con **`TID251`** importar `mlflow` en `src/domain/`, `src/application/` y `src/adapters/inbound/`: todo el código de evaluación vive en `evals/` y depende de `src/`, nunca al revés (Constitución v1.4.0, Principios II, IV y VII).

2. **Sesgos del *LLM-as-a-Judge***: Explica cómo influye separar `GEMINI_JUDGE_MODEL` de
`GEMINI_MODEL` y activar `generate_rationale_first=True` para mitigar el sesgo de auto-preferencia y
el sesgo de verbosidad, y por qué el acuerdo simple puede engañar si casi todos los casos son `"yes"`.

   El **sesgo de auto-preferencia** aparece cuando un modelo juzga sus propias salidas y tiende a aprobarlas. Usar un modelo de juez distinto al del agente (`GEMINI_JUDGE_MODEL=gemini-3.1-flash-lite` frente a `GEMINI_MODEL=gemini-3.5-flash-lite`) lo reduce, aunque ambos siguen siendo de la misma familia Gemini, así que la mitigación es parcial. Además, el juez no ve las expectativas, solo la entrada y la salida, para que califique la justificación y no la respuesta "correcta". `generate_rationale_first=True` obliga al juez a razonar criterio por criterio antes de emitir el veredicto. Eso limita el anclaje en una primera impresión y el **sesgo de verbosidad** (preferir textos más largos o "técnicos"), porque el veredicto debe salir de comprobaciones explícitas y no del tono del texto. Aun así, la auditoría mostró inconsistencias (`TRIAGE-04` frente a `TRIAGE-07`). El **acuerdo simple engaña** cuando casi todos los casos son `yes`: un juez que respondiera siempre `yes` obtendría un 90 % sin evaluar nada. En nuestra auditoría, el 80 % de acuerdo equivale a κ ≈ −0.11.

3. **Orden Causal (`ADR-006` $\rightarrow$ Constitución $\rightarrow$ Spec Kit `006`)**: Resume qué
ambigüedades clarificó `/speckit.clarify` y qué inconsistencias detectó o previno `/speckit.analyze`
antes de implementar la suite de triaje.

   Primero se registró la decisión de plataforma (ADR-007), luego se enmendó la Constitución (v1.3.0: Principio VII de evaluación aislada; v1.4.0: `evals/` puede instanciar adaptadores de salida concretos) y finalmente se especificó, planificó e implementó la spec `006`.

   **`/speckit.clarify` fijó 6 ambigüedades:**
   - el Golden Dataset exacto de 10 casos y sus etiquetas;
   - el identificador evaluado (los casos basados en el corpus usan su `INC-XXXX` para que el agente no se recupere a sí mismo del historial);
   - la auditoría humana sobre las justificaciones de una ejecución concreta;
   - los criterios del juez;
   - los 4 scorers exactos;
   - el runner (`MLFLOW_TRACKING_URI`, `prepare_eval_environment()`, `RuleBasedTriageClassifier(strategy="heuristic_baseline")`; la solicitud decía `strategy_name`, un parámetro que no existe).

   **`/speckit.analyze` detectó antes de implementar:**
   - un conflicto **CRITICAL** con la Constitución: el runner instanciaba adaptadores concretos que el Principio II solo permitía obtener vía `factory.py` (se resolvió con la enmienda v1.4.0);
   - que la concordancia del juez no se mostraba en cada ejecución (FR-009 / SC-005);
   - que un escenario BDD sobre el comportamiento del juez no se podía probar offline;
   - la diferencia entre "puntuación 0/1" y `yes`/`no`;
   - el riesgo de que las pruebas escribieran trazas de MLflow dentro del repositorio.
---
## 4. Evidencia de Verificación
### 4.1 Análisis Estático (`uv run ruff check src/ evals/ tests/`) y Suite *Offline* (`uv run pytest -v`)
```text
[Pega aquí la salida completa de uv run ruff check src/ evals/ tests/ y uv run pytest -v con el 100%
en PASSED]
```



```text
$ uv run ruff check src/ evals/ tests/
All checks passed!

$ uv run pytest -v
============================= test session starts =============================
platform win32 -- Python 3.12.12, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\USUARIO\Documents\DIPLOMADO\MODULO 3\Taller autonomo\week-1\starter-project\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\USUARIO\Documents\DIPLOMADO\MODULO 3\Taller autonomo\week-1\starter-project
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, langsmith-0.16.3
collecting ... collected 198 items

tests/test_evals_dedup.py::test_decision_exacta_acierta_sin_importar_el_orden PASSED [  0%]
tests/test_evals_dedup.py::test_decision_exacta_falla_con_falso_positivo_y_lo_nombra PASSED [  1%]
tests/test_evals_dedup.py::test_decision_exacta_falla_con_decision_invertida PASSED [  1%]
tests/test_evals_dedup.py::test_estrategia_del_agente[heuristic_fallback-llm_verified-no] PASSED [  2%]
tests/test_evals_dedup.py::test_estrategia_del_agente[heuristic_fallback-semantic_short_circuit-no] PASSED [  2%]
tests/test_evals_dedup.py::test_estrategia_del_agente[llm_verified-llm_verified-yes] PASSED [  3%]
tests/test_evals_dedup.py::test_estrategia_del_agente[semantic_short_circuit-llm_verified-no] PASSED [  3%]
tests/test_evals_dedup.py::test_estrategia_del_agente[semantic_short_circuit-semantic_short_circuit-yes] PASSED [  4%]
tests/test_evals_dedup.py::test_estrategia_del_agente[llm_verified-semantic_short_circuit-no] PASSED [  4%]
tests/test_evals_dedup.py::test_estrategia_del_agente[group_key_heuristic-llm_verified-no] PASSED [  5%]
tests/test_evals_dedup.py::test_estrategia_del_agente[llm_verified-langgraph_semantic_agent-yes] PASSED [  5%]
tests/test_evals_dedup.py::test_estrategia_del_agente[heuristic_fallback-langgraph_semantic_agent-no] PASSED [  6%]
tests/test_evals_dedup.py::test_estrategia_del_agente[group_key_heuristic-langgraph_semantic_agent-no] PASSED [  6%]
tests/test_evals_dedup.py::test_estrategia_del_agente[semantic_short_circuit-langgraph_semantic_agent-no] PASSED [  7%]
tests/test_evals_dedup.py::test_juez_usa_gemini_judge_model PASSED       [  7%]
tests/test_evals_dedup.py::test_juez_por_defecto_es_gemini_2_5_flash PASSED [  8%]
tests/test_evals_dedup.py::test_juez_solo_usa_variables_reservadas PASSED [  8%]
tests/test_evals_dedup.py::test_inputs_tienen_exactamente_las_4_llaves_de_predict_fn PASSED [  9%]
tests/test_evals_dedup.py::test_predict_fn_es_el_span_raiz_con_inputs_y_salida PASSED [  9%]
tests/test_evals_dedup.py::test_load_dedup_dataset_rechaza_llaves_extra PASSED [ 10%]
tests/test_evals_dedup.py::test_golden_set_es_coherente_con_el_corpus_canonico PASSED [ 10%]
tests/test_evals_dedup.py::test_baseline_heuristico_offline_sobre_el_corpus PASSED [ 11%]
tests/test_evals_inspect.py::test_tabla_comparativa_con_ambas_corridas_y_guion_si_falta PASSED [ 11%]
tests/test_evals_inspect.py::test_casos_ordenados_por_incident_id PASSED [ 12%]
tests/test_evals_inspect.py::test_detalle_incluye_salida_rationale_expectativas_y_feedback PASSED [ 12%]
tests/test_evals_inspect.py::test_render_es_determinista PASSED          [ 13%]
tests/test_evals_inspect.py::test_latest_runs_by_name_elige_la_mas_reciente_y_solo_metricas_mean PASSED [ 13%]
tests/test_evals_inspect.py::test_trace_to_case_separa_expectativas_y_feedbacks PASSED [ 14%]
tests/test_evals_seed_corpus.py::test_inc_1001_conserva_la_clave_canonica_de_semanas_2_y_3 PASSED [ 14%]
tests/test_evals_seed_corpus.py::test_corpus_tiene_exactamente_los_8_incidentes_canonicos PASSED [ 15%]
tests/test_evals_seed_corpus.py::test_siembra_excluye_las_consultas_de_duplicacion PASSED [ 15%]
tests/test_evals_seed_corpus.py::test_siembra_asigna_metadatos_canonicos_y_estado_open PASSED [ 16%]
tests/test_evals_seed_corpus.py::test_sembrar_dos_veces_es_idempotente PASSED [ 16%]
tests/test_evals_seed_corpus.py::test_acepta_la_base_aislada_de_evaluacion PASSED [ 17%]
tests/test_evals_seed_corpus.py::test_bloquea_la_base_operativa_incidentops[postgresql://incidentops:incidentops@localhost:5432/incidentops-None] PASSED [ 17%]
tests/test_evals_seed_corpus.py::test_bloquea_la_base_operativa_incidentops[postgresql://incidentops:incidentops@localhost:5432/incidentops-postgresql://incidentops:incidentops@localhost:5432/incidentops] PASSED [ 18%]
tests/test_evals_seed_corpus.py::test_bloquea_la_base_operativa_incidentops[postgresql://incidentops:incidentops@localhost:5433/incidentops-None] PASSED [ 18%]
tests/test_evals_seed_corpus.py::test_bloquea_la_base_operativa_incidentops[postgresql://incidentops:incidentops@localhost:5433/incidentops-postgresql://incidentops:incidentops@localhost:5432/incidentops] PASSED [ 19%]
tests/test_evals_seed_corpus.py::test_rechaza_urls_de_evaluacion_inseguras[environ0] PASSED [ 19%]
tests/test_evals_seed_corpus.py::test_rechaza_urls_de_evaluacion_inseguras[environ1] PASSED [ 20%]
tests/test_evals_seed_corpus.py::test_rechaza_urls_de_evaluacion_inseguras[environ2] PASSED [ 20%]
tests/test_evals_seed_corpus.py::test_rechaza_urls_de_evaluacion_inseguras[environ3] PASSED [ 21%]
tests/test_evals_seed_corpus.py::test_rechaza_urls_de_evaluacion_inseguras[environ4] PASSED [ 21%]
tests/test_evals_seed_corpus.py::test_rechaza_urls_de_evaluacion_inseguras[environ5] PASSED [ 22%]
tests/test_evals_seed_corpus.py::test_reset_rechaza_la_base_operativa_sin_conectarse PASSED [ 22%]
tests/test_langgraph_duplicate_detector.py::test_heuristico_excluye_el_propio_y_resueltos PASSED [ 23%]
tests/test_langgraph_duplicate_detector.py::test_heuristico_clave_mal_formada PASSED [ 23%]
tests/test_langgraph_duplicate_detector.py::test_cumplen_el_puerto PASSED [ 24%]
tests/test_langgraph_duplicate_detector.py::test_sin_candidatos_corto_circuita_sin_llm PASSED [ 24%]
tests/test_langgraph_duplicate_detector.py::test_llm_confirma_uno_y_rechaza_falso_positivo PASSED [ 25%]
tests/test_langgraph_duplicate_detector.py::test_error_del_store_va_a_fallback PASSED [ 25%]
tests/test_langgraph_duplicate_detector.py::test_error_del_llm_va_a_fallback PASSED [ 26%]
tests/test_langgraph_duplicate_detector.py::test_sin_api_key_va_a_fallback PASSED [ 26%]
tests/test_mcp_server.py::test_expone_las_seis_herramientas PASSED       [ 27%]
tests/test_mcp_server.py::test_triage_incident_devuelve_json_limpio PASSED [ 27%]
tests/test_mcp_server.py::test_triage_incident_texto_vacio_es_400 PASSED [ 28%]
tests/test_mcp_server.py::test_create_incident_persiste_y_evalua_sla PASSED [ 28%]
tests/test_mcp_server.py::test_create_incident_duplicado_es_400 PASSED   [ 29%]
tests/test_mcp_server.py::test_evaluate_incident_sla_inexistente_es_404 PASSED [ 29%]
tests/test_mcp_server.py::test_fecha_invalida_o_con_zona_es_400 PASSED   [ 30%]
tests/test_mcp_server.py::test_resumen_vacio PASSED                      [ 30%]
tests/test_mcp_server.py::test_check_health_ok PASSED                    [ 31%]
tests/test_mcp_server.py::test_cero_print_a_stdout PASSED                [ 31%]
tests/test_mcp_server.py::test_docstrings_completos PASSED               [ 32%]
tests/test_pgvector_semantic_store.py::test_cumple_el_puerto_semantico PASSED [ 32%]
tests/test_pgvector_semantic_store.py::test_extension_se_crea_antes_de_register_vector PASSED [ 33%]
tests/test_pgvector_semantic_store.py::test_sin_api_key_falla_con_mensaje_claro PASSED [ 33%]
tests/test_pgvector_semantic_store.py::test_indexa_y_busca_con_filtros SKIPPED [ 34%]
tests/test_spec_001_triage.py::test_caida_critica_http_502_en_pasarela_de_pagos PASSED [ 34%]
tests/test_spec_001_triage.py::test_cuenta_individual_bloqueada_mencionando_hoy PASSED [ 35%]
tests/test_spec_001_triage.py::test_entradas_vacias_o_con_solo_espacios PASSED [ 35%]
tests/test_spec_001_triage.py::test_paridad_en_cli PASSED                [ 36%]
tests/test_spec_002_summary.py::test_bdd_resumen_http_incluye_incumplimientos_y_excluye_resueltos PASSED [ 36%]
tests/test_spec_002_summary.py::test_bdd_resumen_http_vacio_sin_incidentes_activos PASSED [ 37%]
tests/test_spec_002_summary.py::test_bdd_incidente_vencido_se_cuenta_como_incumplimiento_http PASSED [ 37%]
tests/test_spec_002_summary.py::test_bdd_paridad_resumen_http_cli_mismo_conjunto PASSED [ 38%]
tests/test_spec_002_summary.py::test_bdd_resumen_cli_vacio_sin_incidentes_activos PASSED [ 38%]
tests/test_spec_002_summary.py::test_bdd_filtro_por_componente_limita_resumen PASSED [ 39%]
tests/test_spec_002_summary.py::test_bdd_filtro_componente_sin_incidentes_activos PASSED [ 39%]
tests/test_spec_002_summary.py::test_bdd_sin_filtro_incluye_todos_los_componentes PASSED [ 40%]
tests/test_spec_002_summary.py::test_bdd_sqlite_incident_repository_cumple_el_puerto PASSED [ 40%]
tests/test_spec_002_summary.py::test_bdd_resumen_es_solo_lectura_sin_efectos_secundarios PASSED [ 41%]
tests/test_spec_002_summary.py::test_bdd_resumen_responde_en_menos_de_dos_segundos_con_cien_incidentes PASSED [ 41%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_200_conectado PASSED [ 42%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_503_doble_de_prueba PASSED [ 42%]
tests/test_spec_004_runtime_health.py::test_bdd_health_cli_exit0_conectado PASSED [ 43%]
tests/test_spec_004_runtime_health.py::test_bdd_health_cli_exit1_no_disponible PASSED [ 43%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_idempotente_repetible PASSED [ 44%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_refleja_cambio_de_estado_sin_cache PASSED [ 44%]
tests/test_spec_004_runtime_health.py::test_sqlite_repository_cumple_incident_repository_port PASSED [ 45%]
tests/test_spec_004_runtime_health.py::test_postgres_repository_cumple_incident_repository_port_estructural PASSED [ 45%]
tests/test_spec_004_runtime_health.py::test_create_repository_esquema_sqlite PASSED [ 46%]
tests/test_spec_004_runtime_health.py::test_get_incident_repository_sin_database_url_usa_sqlite_memoria PASSED [ 46%]
tests/test_spec_004_runtime_health.py::test_create_repository_esquema_postgresql_selecciona_adaptador PASSED [ 47%]
tests/test_spec_004_runtime_health.py::test_create_repository_esquema_no_soportado_lanza_valueerror PASSED [ 47%]
tests/test_spec_004_runtime_health.py::test_dockerfile_usa_python312_slim_y_uv PASSED [ 48%]
tests/test_spec_004_runtime_health.py::test_dockerignore_excluye_entornos_virtuales_y_artefactos_de_prueba PASSED [ 48%]
tests/test_spec_004_runtime_health.py::test_docker_compose_declara_api_y_db_con_healthchecks_y_depends_on PASSED [ 49%]
tests/test_spec_005_triage_agent.py::test_bdd_reporte_parafraseado_clasificado_con_historial PASSED [ 50%]
tests/test_spec_005_triage_agent.py::test_bdd_historial_incluye_abiertos_y_resueltos PASSED [ 50%]
tests/test_spec_005_triage_agent.py::test_historial_excluye_el_propio_incidente PASSED [ 51%]
tests/test_spec_005_triage_agent.py::test_bdd_triaje_continua_sin_incidentes_similares PASSED [ 51%]
tests/test_spec_005_triage_agent.py::test_bdd_triaje_continua_con_busqueda_caida PASSED [ 52%]
tests/test_spec_005_triage_agent.py::test_bdd_sin_credencial_usa_respaldo_determinista PASSED [ 52%]
tests/test_spec_005_triage_agent.py::test_bdd_error_o_timeout_del_proveedor_activa_respaldo[error0] PASSED [ 53%]
tests/test_spec_005_triage_agent.py::test_bdd_error_o_timeout_del_proveedor_activa_respaldo[error1] PASSED [ 53%]
tests/test_spec_005_triage_agent.py::test_bdd_salida_fuera_de_literales_activa_respaldo[overrides0] PASSED [ 54%]
tests/test_spec_005_triage_agent.py::test_bdd_salida_fuera_de_literales_activa_respaldo[overrides1] PASSED [ 54%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_api[  -texto] PASSED [ 55%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_api[INC-1-   ] PASSED [ 55%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_api[-texto] PASSED [ 56%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_api[INC-1-] PASSED [ 56%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_cli[  -texto] PASSED [ 57%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_cli[INC-1-   ] PASSED [ 57%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_cli[-texto] PASSED [ 58%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_cli[INC-1-] PASSED [ 58%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_mcp[  -texto] PASSED [ 59%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_mcp[INC-1-   ] PASSED [ 59%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_mcp[-texto] PASSED [ 60%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_mcp[INC-1-] PASSED [ 60%]
tests/test_spec_005_triage_agent.py::test_bdd_paridad_rest_cli_mcp_campos_nuevos PASSED [ 61%]
tests/test_spec_005_triage_agent.py::test_bdd_compatibilidad_hacia_atras PASSED [ 61%]
tests/test_spec_005_triage_agent.py::test_red_de_seguridad_del_servicio_ante_clasificador_defectuoso PASSED [ 62%]
tests/test_spec_005_triage_agent.py::test_fabrica_sin_clave_usa_respaldo PASSED [ 62%]
tests/test_spec_005_triage_agent.py::test_create_incident_indexa_en_memoria_semantica PASSED [ 63%]
tests/test_spec_005_triage_agent.py::test_create_incident_no_falla_si_indexar_falla PASSED [ 63%]
tests/test_week3_mcp_and_dedup_agent.py::test_duplicado_parafraseado_inc_3101_vs_inc_3102 PASSED [ 64%]
tests/test_week3_mcp_and_dedup_agent.py::test_rechaza_falso_positivo_redis_con_alta_similitud PASSED [ 64%]
tests/test_week3_mcp_and_dedup_agent.py::test_cortocircuito_sin_candidatos_no_llama_al_llm PASSED [ 65%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_automatico_cuando_el_llm_falla PASSED [ 65%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_automatico_cuando_el_store_falla PASSED [ 66%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_create_incident_y_search_similar_incidents PASSED [ 66%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_search_similar_incidents_errores PASSED [ 67%]
tests/test_week3_mcp_and_dedup_agent.py::test_dobles_cumplen_el_puerto_semantico PASSED [ 67%]
tests/test_week3_mcp_and_dedup_agent.py::test_ruff_fronteras_hexagonales_sin_errores PASSED [ 68%]
tests/test_week4_dedup_evals.py::test_load_seed_corpus_carga_exactamente_8_incidentes_sin_las_consultas PASSED [ 68%]
tests/test_week4_dedup_evals.py::test_load_seed_corpus_toma_el_texto_crudo_del_fixture_de_semana_1 PASSED [ 69%]
tests/test_week4_dedup_evals.py::test_load_seed_corpus_falla_si_falta_un_incidente_canonico PASSED [ 69%]
tests/test_week4_dedup_evals.py::test_seed_eval_corpus_con_repositorio_y_store_falsos PASSED [ 70%]
tests/test_week4_dedup_evals.py::test_seed_eval_corpus_sin_memoria_semantica_y_dos_veces PASSED [ 70%]
tests/test_week4_dedup_evals.py::test_acepta_la_base_aislada_db_eval[None-postgresql://incidentops:incidentops@localhost:5433/incidentops_eval] PASSED [ 71%]
tests/test_week4_dedup_evals.py::test_acepta_la_base_aislada_db_eval[None-postgresql://incidentops:incidentops@db-eval:5432/incidentops_eval] PASSED [ 71%]
tests/test_week4_dedup_evals.py::test_acepta_la_base_aislada_db_eval[postgresql://incidentops:incidentops@localhost:5432/incidentops-postgresql://incidentops:incidentops@localhost:5433/incidentops_eval] PASSED [ 72%]
tests/test_week4_dedup_evals.py::test_acepta_la_base_aislada_db_eval[postgresql://incidentops:incidentops@localhost:5432/incidentops-postgresql://incidentops:incidentops@db-eval:5432/incidentops_eval] PASSED [ 72%]
tests/test_week4_dedup_evals.py::test_rechaza_base_operativa_o_url_vacia_con_value_error[operativa] PASSED [ 73%]
tests/test_week4_dedup_evals.py::test_rechaza_base_operativa_o_url_vacia_con_value_error[operativa-igual-a-database-url] PASSED [ 73%]
tests/test_week4_dedup_evals.py::test_rechaza_base_operativa_o_url_vacia_con_value_error[incidentops-en-5433] PASSED [ 74%]
tests/test_week4_dedup_evals.py::test_rechaza_base_operativa_o_url_vacia_con_value_error[servicio-db] PASSED [ 74%]
tests/test_week4_dedup_evals.py::test_rechaza_base_operativa_o_url_vacia_con_value_error[ausente] PASSED [ 75%]
tests/test_week4_dedup_evals.py::test_rechaza_base_operativa_o_url_vacia_con_value_error[vacia] PASSED [ 75%]
tests/test_week4_dedup_evals.py::test_rechaza_base_operativa_o_url_vacia_con_value_error[solo-espacios] PASSED [ 76%]
tests/test_week4_dedup_evals.py::test_golden_set_tiene_8_casos_validos_y_balanceados PASSED [ 76%]
tests/test_week4_dedup_evals.py::test_golden_set_duplicados_y_no_duplicados_por_categoria PASSED [ 77%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact_devuelve_feedback_yes_no[duplicado-exacto] PASSED [ 77%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact_devuelve_feedback_yes_no[unico-exacto] PASSED [ 78%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact_devuelve_feedback_yes_no[falso-positivo] PASSED [ 78%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact_devuelve_feedback_yes_no[omitido] PASSED [ 79%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact_devuelve_feedback_yes_no[decision-invertida] PASSED [ 79%]
tests/test_week4_dedup_evals.py::test_duplicate_decision_exact_es_yes_si_la_salida_replica_el_golden_set PASSED [ 80%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy_devuelve_feedback_yes_no[llm_verified-langgraph_semantic_agent-yes] PASSED [ 80%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy_devuelve_feedback_yes_no[semantic_short_circuit-semantic_short_circuit-yes] PASSED [ 81%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy_devuelve_feedback_yes_no[heuristic_fallback-langgraph_semantic_agent-no] PASSED [ 81%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy_devuelve_feedback_yes_no[heuristic_fallback-semantic_short_circuit-no] PASSED [ 82%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy_devuelve_feedback_yes_no[llm_verified-semantic_short_circuit-no] PASSED [ 82%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy_devuelve_feedback_yes_no[semantic_short_circuit-langgraph_semantic_agent-no] PASSED [ 83%]
tests/test_week4_dedup_evals.py::test_short_circuit_strategy_devuelve_feedback_yes_no[group_key_heuristic-langgraph_semantic_agent-no] PASSED [ 83%]
tests/test_week4_dedup_evals.py::test_juez_se_construye_con_uri_gemini_sin_red PASSED [ 84%]
tests/test_week4_dedup_evals.py::test_juez_argumento_explicito_gana_a_la_variable_de_entorno PASSED [ 84%]
tests/test_week4_dedup_evals.py::test_render_tabla_comparativa_de_corridas PASSED [ 85%]
tests/test_week4_dedup_evals.py::test_render_detalle_caso_por_caso_con_feedback PASSED [ 85%]
tests/test_week4_dedup_evals.py::test_render_sin_metricas_y_determinista PASSED [ 86%]
tests/test_week4_triage_evals.py::test_bdd_ambos_motores_se_evaluan_sobre_el_mismo_conjunto PASSED [ 86%]
tests/test_week4_triage_evals.py::test_bdd_severidad_y_equipo_se_puntuan_contra_lo_esperado PASSED [ 87%]
tests/test_week4_triage_evals.py::test_bdd_metricas_deterministas_reproducibles PASSED [ 87%]
tests/test_week4_triage_evals.py::test_bdd_conjunto_de_referencia_valido_y_con_cobertura PASSED [ 88%]
tests/test_week4_triage_evals.py::test_bdd_respuesta_fuera_de_contrato_se_penaliza PASSED [ 88%]
tests/test_week4_triage_evals.py::test_bdd_caso_no_resuelto_por_el_agente_no_cumple_estrategia PASSED [ 89%]
tests/test_week4_triage_evals.py::test_bdd_rechaza_ejecutar_contra_la_base_operativa PASSED [ 89%]
tests/test_week4_triage_evals.py::test_bdd_entorno_de_evaluacion_no_disponible[mlflow---profile eval up -d mlflow] PASSED [ 90%]
tests/test_week4_triage_evals.py::test_bdd_entorno_de_evaluacion_no_disponible[db-eval---profile eval up -d db-eval] PASSED [ 90%]
tests/test_week4_triage_evals.py::test_bdd_falta_la_credencial_del_proveedor PASSED [ 91%]
tests/test_week4_triage_evals.py::test_bdd_juez_se_construye_sin_conexion PASSED [ 91%]
tests/test_week4_triage_evals.py::test_bdd_juez_califica_con_el_modelo_configurado PASSED [ 92%]
tests/test_week4_triage_evals.py::test_bdd_evaluacion_solo_determinista_con_skip_judge PASSED [ 92%]
tests/test_week4_triage_evals.py::test_bdd_concordancia_del_juez_con_el_juicio_humano PASSED [ 93%]
tests/test_week4_triage_evals.py::test_dataset_exige_el_incidente_de_origen_como_identificador PASSED [ 93%]
tests/test_week4_triage_evals.py::test_dataset_rechaza_categoria_invalida_y_texto_vacio PASSED [ 94%]
tests/test_week4_triage_evals.py::test_dataset_rechaza_identificadores_repetidos PASSED [ 94%]
tests/test_week4_triage_evals.py::test_textos_de_semana_1_se_copian_literalmente PASSED [ 95%]
tests/test_week4_triage_evals.py::test_campo_ausente_puntua_no_sin_excepcion[scorer_fn0] PASSED [ 95%]
tests/test_week4_triage_evals.py::test_campo_ausente_puntua_no_sin_excepcion[scorer_fn1] PASSED [ 96%]
tests/test_week4_triage_evals.py::test_campo_ausente_puntua_no_sin_excepcion[scorer_fn2] PASSED [ 96%]
tests/test_week4_triage_evals.py::test_predict_fn_usa_el_respaldo_si_el_clasificador_falla PASSED [ 97%]
tests/test_week4_triage_evals.py::test_predict_fn_marca_similares_fuera_del_corpus PASSED [ 97%]
tests/test_week4_triage_evals.py::test_auditoria_sin_calificar_queda_pendiente PASSED [ 98%]
tests/test_week4_triage_evals.py::test_auditoria_versionada_es_valida PASSED [ 98%]
tests/test_week4_triage_evals.py::test_audit_sin_archivo_no_abre_corridas_ni_exige_credenciales PASSED [ 99%]
tests/test_week4_triage_evals.py::test_informe_caso_por_caso_muestra_campos_de_triaje PASSED [100%]

============================== warnings summary ===============================
tests/test_evals_dedup.py::test_decision_exacta_acierta_sin_importar_el_orden
  C:\Users\USUARIO\Documents\DIPLOMADO\MODULO 3\Taller autonomo\week-1\starter-project\.venv\Lib\site-packages\mlflow\store\tracking\sqlalchemy_store.py:356: SADeprecationWarning: The ``noload`` loader strategy is deprecated and will be removed in a future release.  This option produces incorrect results by returning ``None`` for related items. (deprecated since: 2.1)
    sqlalchemy.orm.configure_mappers()

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
================= 197 passed, 1 skipped, 1 warning in 13.70s ==================
```
> Nota: 197 pruebas `PASSED` y 1 `SKIPPED` (`tests/test_pgvector_semantic_store.py::test_indexa_y_busca_con_filtros`, que necesita un PostgreSQL con pgvector y se omite en la suite offline). Las 27 pruebas de `tests/test_week4_triage_evals.py` (13 `test_bdd_*`) pasan sin red, Docker ni MLflow.

### 4.2 Salidas de Consola de las Corridas en MLflow (`run_dedup_eval` y `run_triage_eval`)
```text
[Pega aquí los resúmenes comparativos impresos en consola y describe brevemente lo verificado en
http://localhost:5000]
```



```text
$ uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-dedup-evals
# Reporte de evaluación: `incidentops-dedup-evals`

## Corridas

- **dedup_heuristic_baseline**: `fe1e045c757747a4b662901bf03e4b78` (2026-12-09 21:58:37.828000+00:00)
- **dedup_langgraph_agent**: `7737e4c39c4042cb8ac51ab2282263b6` (2026-12-09 21:58:47.899000+00:00)

## Métricas comparativas

| métrica | dedup_heuristic_baseline | dedup_langgraph_agent |
|---|---:|---:|
| dedup_rationale_groundedness/mean | 0.250 | 0.750 |
| duplicate_decision_exact/mean | 0.625 | 0.875 |
| short_circuit_strategy/mean | 0.000 | 0.750 |

$ uv run --env-file .env python -m evals.inspect_eval --experiment incidentops-triage-evals
# Reporte de evaluación: `incidentops-triage-evals`

## Corridas

- **triage_langgraph_agent**: `88131fadac7a45d7b95ca574444bb116` (2026-12-10 02:59:00.288000+00:00)
- **triage_rules_baseline**: `d9a34aafa1ac40e0bf1a8a7f85f791e0` (2026-12-10 02:58:11.373000+00:00)

## Métricas comparativas

| métrica | triage_langgraph_agent | triage_rules_baseline |
|---|---:|---:|
| domain_contract_and_strategy/mean | 1.000 | 0.000 |
| severity_exact_match/mean | 0.900 | 0.800 |
| team_exact_match/mean | 0.900 | 0.900 |
| triage_rationale_quality/mean | 0.900 | 0.700 |
```
> Tablas comparativas obtenidas de MLflow con `evals.inspect_eval` para las últimas corridas de cada experimento. En <http://localhost:5000> se verificó que el experimento `incidentops-triage-evals` contiene las corridas `triage_rules_baseline` (`d9a34aaf…`) y `triage_langgraph_agent` (`88131fad…`) con `judge_model = gemini:/gemini-3.1-flash-lite`. Cada traza lleva sus 4 assessments (3 scorers deterministas y `triage_rationale_quality` con su explicación) y las expectativas del Golden Dataset. El experimento `incidentops-dedup-evals` contiene `dedup_heuristic_baseline` y `dedup_langgraph_agent`, cada una con 8 trazas evaluadas.
