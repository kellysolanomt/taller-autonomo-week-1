# Bitácora de Agentes, RAG Semántico y MCP — Semana 3 (`TRIAGE_AGENT_LOG.md`)
**Estudiante(s)**: `Kelly Johana Solano Calderón`
**Fecha**: `2026-12-01`

**Modelo Gemini Utilizado (`GEMINI_MODEL` / `GEMINI_EMBEDDING_MODEL`)**: `gemini-3.5-flash-lite / gemini-embedding-001`

---
## 1. Comparación Empírica: Reglas Deterministas vs. Agente LangGraph de Triaje (Casos 1–6 vía MCP)

| Caso | Descripción Resumida | Clasificación Esperada | Salida `triage_rules.py`(Heurística) | Salida `LangGraphTriageAgent`(vía MCP) | `strategy` & `similar_incident_ids` |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | 502 gateway de pagos | P0, Backend-Core | P0, `payments-gateway`, Backend-Core, `outage` | P0, `payments-gateway`, Backend-Core, `outage` (`INC-A0AAE07B`) | `langgraph_agent` / `[]` (historial vacío) |
| **2** | Checkout caído sin `"502"` | P0, Backend-Core | P0, `payments-gateway`, Backend-Core. Las reglas también lo acertaron, así que este caso no muestra ventaja del agente en severidad. | P0, `payments-gateway`, Backend-Core. Lo agrupó como `checkout-failure`, más preciso que el grupo genérico de pagos (`INC-B783D41F`). | `langgraph_agent` / `[]` (en ese momento aún no había historial). |
| **3** | Cuenta personal bloqueada `"hoy"` | P2, Security-IAM | P3, `infra-certificates`, Platform-SRE. Las reglas se confundieron con la palabra "certificado" y lo trataron como un problema de certificados TLS. | P2, `iam-auth`, Security-IAM, alcance individual. Entendió que era un bloqueo de cuenta y no se dejó llevar por "hoy". Un detalle raro: su `symptom_category` salió `cert_expiry`, que no concuerda con el resto de su respuesta. | `langgraph_agent` / `[]` |
| **4** | Fuga entre empresas (`tenant_id`) | P0/P1, Security-IAM o Backend-Core | P0, `auth-identity`, Security-IAM, `data_exposure`. Acierta en severidad y equipo, pero apunta al componente equivocado. | P0, `invoicing-service`, Security-IAM, `data_exposure`. Acertó también el componente (el endpoint de facturas). | `langgraph_agent` / `[]` |
| **5** | Cobro en carrito (similitud histórica) | P0/P1, y que `similar_incident_ids` traiga los incidentes de los casos 1 y 2 | P3, `payments-gateway`, Backend-Core, `other`. Las reglas no reconocen el síntoma y lo dejan en la prioridad más baja. | P0, `payments-gateway`, Backend-Core. La primera vez lo clasificó como `checkout`. | **Primera corrida: fallaba** `similar_incident_ids` salía vacío porque la memoria semántica nunca se llenaba: al crear un incidente no se guardaba su embedding en pgvector, y además el servidor MCP no tenía conectada la búsqueda (devolvía 503). Se le pidió a Claude que hiciera las correcciones. Ahora `create_incident` indexa cada incidente al registrarlo, el servidor MCP recibe la misma búsqueda que usa el agente, y si pgvector falla se avisa por `stderr` en vez de callarse. Se reindexaron los 5 incidentes que ya estaban. **Resultado después de la corrección:** `["INC-B783D41F", "INC-3202", "INC-A0AAE07B"]` con similitud 0.82, 0.78 y 0.74, o sea que aparecen los casos 2 y 1. Esto se comprobó en un proceso nuevo; falta repetirlo por MCP después de reconectar el servidor. |
| **6** | Ejecución sin `GEMINI_API_KEY` (*Fallback*) | `heuristic_fallback`, sin error | P3, `payments-gateway`, Backend-Core | No aplica: sin la clave no se llama al agente. | `heuristic_fallback` / `[]`. La aplicación no falló (código de salida 0) y respondió con las reglas. Eso sí, clasificó más bajo (P3) que el agente (P0) para el mismo texto. |

*Evidencia:*

![Corridas de casos de prueba a través del MCP ](img\entrega3\paso1-1.png) 

---
## 2. Arquitectura Agéntica, Recuperación Semántica y MCP

1. **MCP como Adaptador Primario Hexagonal**: Explica cómo se integró
`src/adapters/inbound/mcp_server.py` sobre `IncidentService` sin duplicar lógica de
negocio ni contaminar `src/domain/`, y por qué el transporte `stdio` exige enviar logs
únicamente a `sys.stderr`.

   
   MCP es el protocolo que permite que un asistente de IA (como Claude) use las funciones de
   nuestra aplicación como "herramientas". El archivo `src/adapters/inbound/mcp_server.py` es solo
   una puerta de entrada más, igual que la API REST y la línea de comandos: recibe lo que pide el
   asistente, se lo pasa a `IncidentService` y devuelve la respuesta en JSON. Las reglas de
   negocio (cómo se clasifica, cómo se calcula el SLA) siguen viviendo en un único lugar, así que
   no se copió ninguna lógica. Tampoco se tocó `src/domain/`: el núcleo no sabe que existe MCP, ni
   LangGraph, ni Gemini. Esa separación incluso se vigila con una herramienta (`ruff`) que falla
   si alguien intenta importar algo prohibido desde el lugar equivocado.

   **Por qué los mensajes de diagnóstico van a `stderr`.** Un programa tiene dos "tuberías" de
   salida: `stdout` (la salida normal) y `stderr` (la de avisos y errores). Cuando el servidor MCP
   corre con el transporte `stdio`, el asistente y el servidor se hablan precisamente por
   `stdout`, usando mensajes con un formato muy estricto (JSON-RPC). Si el servidor imprimiera
   ahí un aviso cualquiera, como "no pude conectar a la base", el asistente lo leería como si
   fuera parte de la conversación y se rompería la comunicación. Por eso todo aviso va por
   `stderr`, que es un canal aparte que no interfiere. Esto lo aplicamos de nuevo al corregir el
   caso 5: el aviso de "no se pudo indexar el incidente" sale por `stderr`.

2. **RAG sobre Historial de Incidentes vs. Búsqueda Pura**: Explica qué aportó la
herramienta/nodo `retrieve_similar_incidents` sobre `pgvector` dentro del Agente de
Triaje, y compárala con el patrón *Retrieve + Verify* del Agente de Duplicados visto en
la Práctica Guiada.

   RAG significa que, antes de responder, el agente primero consulta una memoria y luego usa lo
   que encontró como contexto. El nodo `retrieve_similar_incidents` toma el texto del reporte y
   busca en `pgvector` (una extensión de PostgreSQL que guarda cada incidente como un
   *embedding*, una lista de números que representa su significado) los hasta 3 incidentes más
   parecidos, sin importar si están abiertos o resueltos. Con eso el agente mantiene coherentes
   el componente, el equipo y la clave de duplicado con lo que ya se vio antes.
   Una búsqueda pura habría devuelto una lista de parecidos y ya, sin decidir nada; aquí lo
   encontrado alimenta una clasificación completa.

   Se parece al agente de duplicados de la práctica guiada (*Retrieve + Verify*): ambos empiezan
   recuperando candidatos por similitud y ambos tienen un camino de respaldo si algo falla. La
   diferencia es qué hacen después. El de duplicados recupera y luego **verifica** con el modelo si
   cada candidato es realmente un duplicado (responde sí o no). El de triaje recupera y luego
   **razona** para producir una clasificación nueva. Además, el de duplicados tiene un atajo
   cuando la similitud ya es muy alta, y el de triaje no.

   **Hallazgo del caso 5:** Al principio `similar_incident_ids` salía vacío.
   La causa era que la memoria nunca se llenaba: al registrar un incidente no se guardaba su
   embedding, y el servidor MCP tampoco tenía conectada la búsqueda. Las pruebas automáticas
   estaban en verde porque usan una memoria falsa que ya viene con datos, así que no podían
   notarlo. Se corrigió haciendo que `create_incident` indexe cada incidente al registrarlo, y
   ahora el caso 5 devuelve los casos 2 y 1 como similares.

3. **Resiliencia y *Fallback* Determinista**: ¿Qué riesgos operativos mitiga conservar
`RuleBasedTriageClassifier` detrás de `TriageClassifierPort` cuando se opera con APIs
gratuitas de Gemini?

   "Determinista" significa que el mismo texto siempre da el mismo resultado. Conservar
   `RuleBasedTriageClassifier` (las reglas de siempre) detrás de `TriageClassifierPort` (el
   contrato que cualquier clasificador debe cumplir) es el seguro del sistema. Con las APIs
   gratuitas de Gemini pueden pasar varias cosas: se acaba la cuota, el servicio tarda más de 10
   segundos, no hay internet, falta la clave, o el modelo contesta algo inválido (por ejemplo una
   severidad "P9"). En cualquiera de esos casos el sistema no se cae: responde con las reglas y lo
   marca con `strategy="heuristic_fallback"`, para que quien lea la respuesta sepa que no la
   decidió el agente.

   Se comprobó en el caso 6: sin `GEMINI_API_KEY` el programa terminó bien y respondió. El
   precio es la calidad: con las reglas el mismo reporte del caso 5 salió P3 y con el agente
   salió P0. Es decir, el respaldo garantiza que siempre haya respuesta, pero no que sea tan buena.
   Además se protege en dos capas: el propio grafo del agente tiene un nodo de respaldo, y
   `IncidentService` tiene una red de seguridad por si algún clasificador futuro falla de una
   forma que nadie previó.

4. **Orden Causal (`ADR-005` $\rightarrow$ Constitución $\rightarrow$ Spec Kit)**:
Resume qué ambigüedades resolvió `/speckit.clarify` y qué validó `/speckit.analyze`
antes de implementar `005-langgraph-triage-agent`.

   Primero se decidió la arquitectura y después se escribió la especificación. ADR-005 fijó que
   el MCP solo delega en `IncidentService` y manda sus avisos a `stderr`. ADR-006 decidió que el
   agente de triaje va detrás de un puerto, con las reglas como línea base. Esas decisiones
   subieron a la constitución (de la versión 1.1.0 a la 1.2.0) como el Principio VI, que exige que
   el respaldo exista siempre. Solo entonces se escribió `specs/005-langgraph-triage-agent/`. Un
   detalle: la solicitud original citaba "ADR-005" para la decisión del agente, pero ese número ya
   era del MCP; la decisión del agente es ADR-006, y quedó anotado en el plan.

   **Aclaraciones de `/speckit.clarify`:** Clarify aclaró cinco dudas que la spec no respondía:
   - Qué valor tiene `strategy` si el agente nunca se intentó (`heuristic`) y si se intentó y
     falló (`heuristic_fallback`).
   - Qué pasa con `similar_incident_ids` si el agente falla después de haber encontrado
     parecidos: se conservan.
   - Cuánto esperar al modelo antes de rendirse: 10 segundos, configurable.
   - Si un incidente puede aparecer como parecido a sí mismo: nunca.
   - Si `create_incident` también devuelve `strategy` y `similar_incident_ids`: sí.

   **Validaciones de `/speckit.analyze`:** Antes de implementar encontró dos problemas que se
   corrigieron: las pruebas dependían de tener `GEMINI_API_KEY` (se arregló con una configuración
   que la borra en cada prueba), y ADR-006 ubicaba mal el clasificador de reglas (se movió a los
   adaptadores de salida). Al volver a correrlo con todo implementado, no encontró violaciones de la
   constitución y los 7 requisitos funcionales tenían tarea (13 de 14 requisitos en total, 93 %).
   Pero encontró una brecha que se nos había escapado: ninguna parte de la especificación decía
   que había que llenar la memoria al registrar un incidente. Esa es la misma falla que vimos en
   el caso 5, y es la lección principal: las pruebas con datos falsos pasaban, pero el sistema real
   no funcionaba hasta que lo probamos de punta a punta.
---
## 3. Evidencia de Verificación
### 3.1 Análisis Estático (`uv run ruff check src/`) y Suite de Pruebas (`uv run pytest -v`)
```text
`uv run ruff check src/`

kelly@KELLYLAPTOP UCRT64 ~/Documents/DIPLOMADO/MODULO 3/Practicas/taller-autonomo-week-1/week-1/starter-project (main)
$ uv run ruff check src/
All checks passed!


`uv run pytest -v`

kelly@KELLYLAPTOP UCRT64 ~/Documents/DIPLOMADO/MODULO 3/Practicas/taller-autonomo-week-1/week-1/starter-project (main)
$ uv run pytest -v
============================================================ test session starts ============================================================
platform win32 -- Python 3.12.16, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\kelly\Documents\DIPLOMADO\MODULO 3\Practicas\taller-autonomo-week-1\week-1\starter-project\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\kelly\Documents\DIPLOMADO\MODULO 3\Practicas\taller-autonomo-week-1\week-1\starter-project
configfile: pyproject.toml
testpaths: tests
plugins: anyio-4.16.0, langsmith-0.16.3
collected 90 items                                                                                                                           

tests/test_langgraph_duplicate_detector.py::test_heuristico_excluye_el_propio_y_resueltos PASSED                                       [  1%]
tests/test_langgraph_duplicate_detector.py::test_heuristico_clave_mal_formada PASSED                                                   [  2%]
tests/test_langgraph_duplicate_detector.py::test_cumplen_el_puerto PASSED                                                              [  3%]
tests/test_langgraph_duplicate_detector.py::test_sin_candidatos_corto_circuita_sin_llm PASSED                                          [  4%]
tests/test_langgraph_duplicate_detector.py::test_llm_confirma_uno_y_rechaza_falso_positivo PASSED                                      [  5%]
tests/test_langgraph_duplicate_detector.py::test_error_del_store_va_a_fallback PASSED                                                  [  6%]
tests/test_langgraph_duplicate_detector.py::test_error_del_llm_va_a_fallback PASSED                                                    [  7%]
tests/test_langgraph_duplicate_detector.py::test_sin_api_key_va_a_fallback PASSED                                                      [  8%]
tests/test_mcp_server.py::test_expone_las_seis_herramientas PASSED                                                                     [ 10%]
tests/test_mcp_server.py::test_triage_incident_devuelve_json_limpio PASSED                                                             [ 11%]
tests/test_mcp_server.py::test_triage_incident_texto_vacio_es_400 PASSED                                                               [ 12%]
tests/test_mcp_server.py::test_create_incident_persiste_y_evalua_sla PASSED                                                            [ 13%]
tests/test_mcp_server.py::test_create_incident_duplicado_es_400 PASSED                                                                 [ 14%]
tests/test_mcp_server.py::test_evaluate_incident_sla_inexistente_es_404 PASSED                                                         [ 15%]
tests/test_mcp_server.py::test_fecha_invalida_o_con_zona_es_400 PASSED                                                                 [ 16%]
tests/test_mcp_server.py::test_resumen_vacio PASSED                                                                                    [ 17%]
tests/test_mcp_server.py::test_check_health_ok PASSED                                                                                  [ 18%]
tests/test_mcp_server.py::test_cero_print_a_stdout PASSED                                                                              [ 20%]
tests/test_mcp_server.py::test_docstrings_completos PASSED                                                                             [ 21%]
tests/test_pgvector_semantic_store.py::test_cumple_el_puerto_semantico PASSED                                                          [ 22%]
tests/test_pgvector_semantic_store.py::test_extension_se_crea_antes_de_register_vector PASSED                                          [ 23%]
tests/test_pgvector_semantic_store.py::test_sin_api_key_falla_con_mensaje_claro PASSED                                                 [ 24%]
tests/test_pgvector_semantic_store.py::test_indexa_y_busca_con_filtros SKIPPED (PGVECTOR_TEST_DSN no definida)                         [ 25%]
tests/test_spec_001_triage.py::test_caida_critica_http_502_en_pasarela_de_pagos PASSED                                                 [ 26%]
tests/test_spec_001_triage.py::test_cuenta_individual_bloqueada_mencionando_hoy PASSED                                                 [ 27%]
tests/test_spec_001_triage.py::test_entradas_vacias_o_con_solo_espacios PASSED                                                         [ 28%]
tests/test_spec_001_triage.py::test_paridad_en_cli PASSED                                                                              [ 30%]
tests/test_spec_002_summary.py::test_bdd_resumen_http_incluye_incumplimientos_y_excluye_resueltos PASSED                               [ 31%]
tests/test_spec_002_summary.py::test_bdd_resumen_http_vacio_sin_incidentes_activos PASSED                                              [ 32%]
tests/test_spec_002_summary.py::test_bdd_incidente_vencido_se_cuenta_como_incumplimiento_http PASSED                                   [ 33%]
tests/test_spec_002_summary.py::test_bdd_paridad_resumen_http_cli_mismo_conjunto PASSED                                                [ 34%]
tests/test_spec_002_summary.py::test_bdd_resumen_cli_vacio_sin_incidentes_activos PASSED                                               [ 35%]
tests/test_spec_002_summary.py::test_bdd_filtro_por_componente_limita_resumen PASSED                                                   [ 36%]
tests/test_spec_002_summary.py::test_bdd_filtro_componente_sin_incidentes_activos PASSED                                               [ 37%]
tests/test_spec_002_summary.py::test_bdd_sin_filtro_incluye_todos_los_componentes PASSED                                               [ 38%]
tests/test_spec_002_summary.py::test_bdd_sqlite_incident_repository_cumple_el_puerto PASSED                                            [ 40%]
tests/test_spec_002_summary.py::test_bdd_resumen_es_solo_lectura_sin_efectos_secundarios PASSED                                        [ 41%]
tests/test_spec_002_summary.py::test_bdd_resumen_responde_en_menos_de_dos_segundos_con_cien_incidentes PASSED                          [ 42%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_200_conectado PASSED                                                       [ 43%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_503_doble_de_prueba PASSED                                                 [ 44%]
tests/test_spec_004_runtime_health.py::test_bdd_health_cli_exit0_conectado PASSED                                                      [ 45%]
tests/test_spec_004_runtime_health.py::test_bdd_health_cli_exit1_no_disponible PASSED                                                  [ 46%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_idempotente_repetible PASSED                                               [ 47%]
tests/test_spec_004_runtime_health.py::test_bdd_health_http_refleja_cambio_de_estado_sin_cache PASSED                                  [ 48%]
tests/test_spec_004_runtime_health.py::test_sqlite_repository_cumple_incident_repository_port PASSED                                   [ 50%]
tests/test_spec_004_runtime_health.py::test_postgres_repository_cumple_incident_repository_port_estructural PASSED                     [ 51%]
tests/test_spec_004_runtime_health.py::test_create_repository_esquema_sqlite PASSED                                                    [ 52%]
tests/test_spec_004_runtime_health.py::test_get_incident_repository_sin_database_url_usa_sqlite_memoria PASSED                         [ 53%]
tests/test_spec_004_runtime_health.py::test_create_repository_esquema_postgresql_selecciona_adaptador PASSED                           [ 54%]
tests/test_spec_004_runtime_health.py::test_create_repository_esquema_no_soportado_lanza_valueerror PASSED                             [ 55%]
tests/test_spec_004_runtime_health.py::test_dockerfile_usa_python312_slim_y_uv PASSED                                                  [ 56%]
tests/test_spec_004_runtime_health.py::test_dockerignore_excluye_entornos_virtuales_y_artefactos_de_prueba PASSED                      [ 57%]
tests/test_spec_004_runtime_health.py::test_docker_compose_declara_api_y_db_con_healthchecks_y_depends_on PASSED                       [ 58%]
tests/test_spec_005_triage_agent.py::test_bdd_reporte_parafraseado_clasificado_con_historial PASSED                                    [ 60%]
tests/test_spec_005_triage_agent.py::test_bdd_historial_incluye_abiertos_y_resueltos PASSED                                            [ 61%]
tests/test_spec_005_triage_agent.py::test_historial_excluye_el_propio_incidente PASSED                                                 [ 62%]
tests/test_spec_005_triage_agent.py::test_bdd_triaje_continua_sin_incidentes_similares PASSED                                          [ 63%]
tests/test_spec_005_triage_agent.py::test_bdd_triaje_continua_con_busqueda_caida PASSED                                                [ 64%]
tests/test_spec_005_triage_agent.py::test_bdd_sin_credencial_usa_respaldo_determinista PASSED                                          [ 65%]
tests/test_spec_005_triage_agent.py::test_bdd_error_o_timeout_del_proveedor_activa_respaldo[error0] PASSED                             [ 66%]
tests/test_spec_005_triage_agent.py::test_bdd_error_o_timeout_del_proveedor_activa_respaldo[error1] PASSED                             [ 67%]
tests/test_spec_005_triage_agent.py::test_bdd_salida_fuera_de_literales_activa_respaldo[overrides0] PASSED                             [ 68%]
tests/test_spec_005_triage_agent.py::test_bdd_salida_fuera_de_literales_activa_respaldo[overrides1] PASSED                             [ 70%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_api[  -texto] PASSED                                          [ 71%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_api[INC-1-   ] PASSED                                         [ 72%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_api[-texto] PASSED                                            [ 73%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_api[INC-1-] PASSED                                            [ 74%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_cli[  -texto] PASSED                                          [ 75%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_cli[INC-1-   ] PASSED                                         [ 76%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_cli[-texto] PASSED                                            [ 77%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_cli[INC-1-] PASSED                                            [ 78%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_mcp[  -texto] PASSED                                          [ 80%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_mcp[INC-1-   ] PASSED                                         [ 81%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_mcp[-texto] PASSED                                            [ 82%]
tests/test_spec_005_triage_agent.py::test_bdd_entradas_vacias_rechazadas_mcp[INC-1-] PASSED                                            [ 83%]
tests/test_spec_005_triage_agent.py::test_bdd_paridad_rest_cli_mcp_campos_nuevos PASSED                                                [ 84%]
tests/test_spec_005_triage_agent.py::test_bdd_compatibilidad_hacia_atras PASSED                                                        [ 85%]
tests/test_spec_005_triage_agent.py::test_red_de_seguridad_del_servicio_ante_clasificador_defectuoso PASSED                            [ 86%]
tests/test_spec_005_triage_agent.py::test_fabrica_sin_clave_usa_respaldo PASSED                                                        [ 87%]
tests/test_spec_005_triage_agent.py::test_create_incident_indexa_en_memoria_semantica PASSED                                           [ 88%]
tests/test_spec_005_triage_agent.py::test_create_incident_no_falla_si_indexar_falla PASSED                                             [ 90%]
tests/test_week3_mcp_and_dedup_agent.py::test_duplicado_parafraseado_inc_3101_vs_inc_3102 PASSED                                       [ 91%]
tests/test_week3_mcp_and_dedup_agent.py::test_rechaza_falso_positivo_redis_con_alta_similitud PASSED                                   [ 92%]
tests/test_week3_mcp_and_dedup_agent.py::test_cortocircuito_sin_candidatos_no_llama_al_llm PASSED                                      [ 93%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_automatico_cuando_el_llm_falla PASSED                                           [ 94%]
tests/test_week3_mcp_and_dedup_agent.py::test_fallback_automatico_cuando_el_store_falla PASSED                                         [ 95%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_create_incident_y_search_similar_incidents PASSED                                    [ 96%]
tests/test_week3_mcp_and_dedup_agent.py::test_mcp_search_similar_incidents_errores PASSED                                              [ 97%]
tests/test_week3_mcp_and_dedup_agent.py::test_dobles_cumplen_el_puerto_semantico PASSED                                                [ 98%]
tests/test_week3_mcp_and_dedup_agent.py::test_ruff_fronteras_hexagonales_sin_errores PASSED                                            [100%]

======================================================= 89 passed, 1 skipped in 5.78s =======================================================

```
### 3.2 Conexión `/mcp` y Respuestas en Conversación Separada de OpenCode (Claude en este caso)
```text

`Conexión incidentops`

incidentops
  MCP server

  Status:           ✔ connected
  Command:          uv run --no-sync --env-file .env python -m src.adapters.inbound.mcp_server
  Config location:  C:\Users\kelly\Documents\DIPLOMADO\MODULO 3\Practicas\taller-autonomo-week-1\week-1\starter-project\.mcp.json
  Capabilities:     6 tools

`Respuestas de Claude (Caso 2 al 5)`

Estos son los JSON completos que devolvió cada herramienta MCP de incidentops, en orden.

Caso 2: create_incident
{
  "incident": {
    "incident_id": "INC-D8199036",
    "title": "Checkout con tarjeta caído en tienda web",
    "component": "payments-gateway",
    "severity": "P0",
    "status": "OPEN",
    "created_at": "2026-12-01T17:26:36.226813",
    "resolved_at": null,
    "symptom_category": "outage"
  },
  "triage": {
    "incident_id": "INC-D8199036",
    "severity": "P0",
    "component": "payments-gateway",
    "rationale": "Caída global de la función crítica de cobros y facturación, afectando a todos los usuarios al intentar finalizar compras.",
    "recommended_team": "Backend-Core",
    "duplicate_group_key": "payments-gateway:checkout_failure",
    "symptom_category": "outage",
    "impact_scope": "global",
    "consistency_ratio": 1.0,
    "strategy": "langgraph_agent",
    "similar_incident_ids": ["INC-B783D41F", "INC-3202", "INC-A0AAE07B"]
  },
  "triage_strategy": "langgraph_agent"
}

Caso 3: triage_incident (CASO-3)
{
  "incident_id": "CASO-3",
  "severity": "P2",
  "component": "user-auth",
  "rationale": "El bloqueo de una cuenta de usuario individual tras intentos fallidos tiene un alcance acotado.",
  "recommended_team": "Security-IAM",
  "duplicate_group_key": "user-auth:account_lockout",
  "symptom_category": "cert_expiry",
  "impact_scope": "individual",
  "consistency_ratio": 1.0,
  "strategy": "langgraph_agent",
  "similar_incident_ids": ["INC-3201", "INC-3202", "INC-A0AAE07B"]
}

Caso 4: triage_incident (CASO-4)
{
  "incident_id": "CASO-4",
  "severity": "P0",
  "component": "invoicing-api",
  "rationale": "El reporte describe exposición de datos financieros entre diferentes tenants debido a un fallo en el parámetro tenant_id, lo cual corresponde a una brecha crítica de seguridad y privacidad.",
  "recommended_team": "Security-IAM",
  "duplicate_group_key": "invoicing-api:data_exposure",
  "symptom_category": "data_exposure",
  "impact_scope": "global",
  "consistency_ratio": 1.0,
  "strategy": "langgraph_agent",
  "similar_incident_ids": ["INC-A0AAE07B", "INC-B783D41F", "INC-3203"]
}

Caso 5: triage_incident (CASO-5)
{
  "incident_id": "CASO-5",
  "severity": "P0",
  "component": "payments-gateway",
  "rationale": "El incidente afecta la funcionalidad crítica de cobros en el carrito para clientes retail, resultando en una caída global de esta función.",
  "recommended_team": "Backend-Core",
  "duplicate_group_key": "payments-gateway:checkout-failure",
  "symptom_category": "other",
  "impact_scope": "global",
  "consistency_ratio": 1.0,
  "strategy": "langgraph_agent",
  "similar_incident_ids": ["INC-B783D41F", "INC-3202", "INC-A0AAE07B"]
}

Hay dos cosas que conviene revisar:
- Caso 3: el agente devolvió symptom_category: "cert_expiry", pero el texto describe un bloqueo de cuenta. La duplicate_group_key sí dice account_lockout, así que la categoría parece mal asignada.
- Caso 5: la duplicate_group_key es payments-gateway:checkout-failure, con guion. En el Caso 2 fue payments-gateway:checkout_failure, con guion bajo. Por eso los dos casos no se agruparían como duplicados, aunque el síntoma es el mismo.


`Respuesta de Claude Caso 6`

kelly@KELLYLAPTOP UCRT64 ~/Documents/DIPLOMADO/MODULO 3/Practicas/taller-autonomo-week-1/week-1/starter-project (main)
$ GEMINI_API_KEY="" uv run python -m src.adapters.inbound.cli triage --incident-id CASO-6 --raw-text "Sigue fallando el cobro en carrito para clientes retail, mismo síntoma en checkout."
{"incident_id": "CASO-6", "severity": "P3", "component": "payments-gateway", "rationale": "Síntoma 'other' con alcance 'global' en payments-gateway -> P3; se enruta a Backend-Core.", "recommended_team": "Backend-Core", "duplicate_group_key": "payments-gateway:other", "symptom_category": "other", "impact_scope": "global", "consistency_ratio": 1.0, "strategy": "heuristic_fallback", "similar_incident_ids": []}

```


![Evidencias respuestas Claude 1 ](img\entrega3\paso3-3.png) 
![Evidencias respuestas Claude 2 ](img\entrega3\paso3-3-2.png) 
![Evidencias respuestas Claude 3 ](img\entrega3\paso3-3-3.png) 