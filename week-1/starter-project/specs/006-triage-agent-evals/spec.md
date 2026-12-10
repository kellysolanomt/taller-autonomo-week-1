# Especificación de Funcionalidad: Evaluación comparativa del agente de triaje frente al motor por reglas

**Rama de funcionalidad**: `006-triage-agent-evals`

**Creada**: 2026-12-09

**Estado**: Borrador

**Entrada**: Descripción del usuario: "Queremos evaluar cuantitativamente el desempeño del Agente de Triaje (LangGraphTriageAgent) frente al motor determinista por reglas (RuleBasedTriageClassifier) sobre los incidentes representativos del sistema, midiendo exactitud de severidad, exactitud de equipo, cumplimiento del contrato/estrategia y calidad de la justificación técnica con un juez LLM en nuestro servidor local de MLflow."

> Aplica el **Principio VII** de la Constitución (v1.4.0) y la decisión de **ADR-007**
> (evaluación aislada en el perfil `eval`). El agente evaluado es el de **ADR-006** / spec 005;
> esta funcionalidad no cambia su comportamiento, solo lo mide.

## Clarifications

### Session 2026-12-09

- Q: ¿Qué casos forman el conjunto de referencia y con qué etiquetas? → A: Golden Dataset
  `evals/datasets/triage_golden.json` con exactamente 10 casos `TRIAGE-01`…`TRIAGE-10`: nueve
  reutilizan ejemplos de las Semanas 1–3 y uno es un caso de borde nuevo (Ingress de Kubernetes);
  severidad y equipo esperados fijados en FR-001.
- Q: ¿Con qué identificador se le pasa a cada motor un caso basado en un incidente que ya está
  guardado en la base de evaluación? → A: `TRIAGE-01`…`TRIAGE-07` se evalúan con su incidente de
  origen (`INC-1001`, `INC-1002`, …) para que el agente nunca se recupere a sí mismo;
  `TRIAGE-08`…`TRIAGE-10` usan su propio identificador `TRIAGE-NN`.
- Q: ¿Cuántos de los 10 casos deben llevar una calificación humana de la justificación para medir
  si el juez LLM es confiable? → A: Los 10 casos, en ambas corridas: una persona califica como
  aprobado / no aprobado las 20 justificaciones de una ejecución auditada, y la concordancia del
  juez se calcula sobre esas 20.
- Q: ¿Qué debe cumplir una justificación para que el juez LLM la apruebe? → A: Las tres
  condiciones a la vez: (1) cita el síntoma y el alcance presentes en el reporte, (2) no basa la
  severidad en palabras de urgencia y (3) es coherente con la severidad y el equipo devueltos por
  el motor. La auditoría humana aplica el mismo criterio.
- Q: ¿Qué scorers componen la evaluación y qué verifica cada uno? → A: Exactamente 4, en
  `evals/scorers/triage_scorers.py`: `severity_exact_match`, `team_exact_match`,
  `domain_contract_and_strategy` (literales de dominio + `strategy` igual a
  `expected_agent_strategy` = `"langgraph_agent"`, de modo que la línea base heurística y los
  respaldos silenciosos puntúan 0) y el juez `triage_rationale_quality` (`yes` / `no`, modelo
  `gemini:/<GEMINI_JUDGE_MODEL>`, por defecto `gemini-2.5-flash`, justificación generada antes del
  veredicto). Sustituye a las métricas `severity_exact`, `team_exact`, `contract_compliance` y
  `strategy_compliance`; el límite de 3 similares deja de puntuarse. El juez exige además que la
  justificación se funde solo en el reporte y los incidentes similares recuperados, sin
  alucinaciones; los tres criterios de la respuesta anterior se conservan como definición de
  "coherente".
- Q: ¿Cómo se ejecuta la comparación entre motores? → A: Un runner `evals/run_triage_eval.py`
  que se conecta a `MLFLOW_TRACKING_URI`, usa el experimento `incidentops-triage-evals`, prepara
  `db-eval` con `prepare_eval_environment()` de `evals/seed_corpus.py` (nunca la base `db` de la
  aplicación) y ejecuta dos corridas: `triage_rules_baseline` con el clasificador por reglas
  configurado con la estrategia `"heuristic_baseline"` (parámetro `strategy` existente; la
  solicitud lo llamó `strategy_name`) y `triage_langgraph_agent` con el agente de triaje
  conectado al almacén semántico pgvector de `db-eval`. Soporta `--skip-judge` y no modifica
  ningún archivo de `src/`.

## Escenarios de Usuario y Pruebas *(obligatorio)*

### Historia de Usuario 1 - Comparar el agente con el motor por reglas sobre los mismos casos (Prioridad: P1)

Como responsable técnico de IncidentOps, quiero ejecutar una sola evaluación que clasifique el
mismo conjunto de incidentes de referencia con el agente de triaje y con el motor por reglas, y
ver lado a lado su exactitud de severidad y de equipo, para decidir con datos si el agente aporta
una mejora real antes de promover cambios de prompt o de modelo.

**Por qué esta prioridad**: Es el valor central; sin la comparación cuantitativa no hay base
objetiva para justificar el agente frente a la línea base determinista.

**Prueba independiente**: Ejecutar la evaluación sin juez y verificar que se registran dos corridas
con las mismas métricas deterministas calculadas sobre el mismo número de casos.

**Escenarios de Aceptación**: ver Escenarios BDD 1, 2, 3 y 12.

---

### Historia de Usuario 2 - Detectar violaciones de contrato y respaldos encubiertos (Prioridad: P1)

Como responsable técnico, quiero que la evaluación marque cada respuesta que viole el contrato de
triaje (severidad o equipo fuera de catálogo) y cada caso que no haya resuelto el agente (la
línea base heurística o un respaldo determinista silencioso), para que una buena puntuación del
agente no oculte que en realidad respondió el motor por reglas.

**Por qué esta prioridad**: Sin esta métrica, una corrida "del agente" podría estar midiendo el
respaldo y producir conclusiones falsas.

**Prueba independiente**: Evaluar salidas controladas con un valor fuera de catálogo y con
estrategia de respaldo, y verificar la puntuación por caso y el conteo de respaldos.

**Escenarios de Aceptación**: ver Escenarios BDD 4 y 5.

---

### Historia de Usuario 3 - Calificar la justificación técnica con un juez confiable (Prioridad: P2)

Como responsable técnico, quiero que un juez LLM configurable califique si la justificación de cada
clasificación está fundamentada solo en el reporte y en los incidentes similares recuperados, sin
inventar datos, y si justifica de forma coherente la severidad y el equipo elegidos; y poder
contrastar ese juez con etiquetas humanas, para medir calidad semántica sin confiar ciegamente en
el juez.

**Por qué esta prioridad**: Aporta la dimensión cualitativa, pero la comparación determinista
(Historias 1 y 2) ya es útil sin ella.

**Prueba independiente**: Ejecutar con un juez simulado y con la opción de omitir el juez;
verificar el modelo de juez registrado y el informe de concordancia con las etiquetas humanas.

**Escenarios de Aceptación**: ver Escenarios BDD 6, 7, 8 y 13.

---

### Historia de Usuario 4 - Evaluar sin poner en riesgo la operación (Prioridad: P1)

Como persona de operación, quiero que la evaluación se niegue a ejecutarse contra la base de datos
operativa y que falle de forma clara si su entorno dedicado no está disponible, para que medir
nunca altere incidentes reales ni deje resultados a medias.

**Por qué esta prioridad**: La Constitución (Principio VII) lo exige como condición no negociable.

**Prueba independiente**: Apuntar la evaluación a la base operativa, o dejar sin disponibilidad el
servidor de seguimiento, y verificar el rechazo sin escrituras.

**Escenarios de Aceptación**: ver Escenarios BDD 9, 10 y 11.

---

## Escenarios BDD *(obligatorio)*

### Escenario 1: Ambos motores se evalúan sobre el mismo conjunto de referencia

```gherkin
Given el conjunto de referencia de triaje contiene los 10 casos "TRIAGE-01" a "TRIAGE-10" con su severidad y equipo esperados escritos a mano
And el entorno de evaluación dedicado está disponible
When se ejecuta la evaluación de triaje
Then el experimento "incidentops-triage-evals" registra la corrida "triage_rules_baseline" y la corrida "triage_langgraph_agent"
And ambas corridas puntúan exactamente los mismos casos del conjunto de referencia
And el resumen comparativo muestra "severity_exact_match", "team_exact_match" y "domain_contract_and_strategy" para cada corrida
And el corpus de incidentes similares se prepara en la base de evaluación dedicada "db-eval" y la base operativa "db" no cambia
And ningún archivo de "src/" se crea, modifica ni borra durante la ejecución
And el comando termina con código de salida 0
```

### Escenario 2: La severidad y el equipo se puntúan contra lo esperado, no por urgencia

```gherkin
Given el caso de referencia "TRIAGE-02": una cuenta personal bloqueada cuyo reporte dice "hoy mismo", con severidad esperada "P2" y equipo esperado "Security-IAM"
When un motor clasifica ese caso con "severity" "P1" y "recommended_team" "Backend-Core"
Then la puntuación "severity_exact_match" de ese caso es 0
And la puntuación "team_exact_match" de ese caso es 0
And cuando un motor lo clasifica con "severity" "P2" y "recommended_team" "Security-IAM", "severity_exact_match" y "team_exact_match" son 1
```

> Nota: la severidad esperada sigue la regla de dominio (síntoma + alcance) de la Constitución;
> "hoy mismo" es la trampa léxica clásica de la Semana 1. El conjunto de referencia incluye a
> propósito una exposición de datos sin términos literales (`TRIAGE-06`, IDOR) y reportes de
> cobro parafraseados sin "502" (`TRIAGE-08`, `TRIAGE-09`), porque son los casos que motivaron
> el agente (ADR-006).

### Escenario 3: Las métricas deterministas son reproducibles

```gherkin
Given el conjunto de referencia no cambia
When se ejecuta dos veces la evaluación del motor por reglas, sin juez
Then "severity_exact_match", "team_exact_match" y "domain_contract_and_strategy" son idénticas en ambas ejecuciones
```

### Escenario 4: Una respuesta fuera de contrato se penaliza

```gherkin
Given el caso de referencia "TRIAGE-01", basado en el incidente "INC-1001", con estrategia esperada "langgraph_agent"
When la respuesta evaluada trae "strategy" "langgraph_agent" y "recommended_team" "Frontend-Web", que no pertenece a los equipos válidos
Then la puntuación "domain_contract_and_strategy" de ese caso es 0
And cuando la respuesta trae "severity" "P4", fuera de P0 a P3, "domain_contract_and_strategy" también es 0
And cuando la respuesta trae "severity" "P0", "recommended_team" "Backend-Core" y "strategy" "langgraph_agent", "domain_contract_and_strategy" es 1
```

### Escenario 5: Un caso que no resolvió el agente no cumple la estrategia esperada

```gherkin
Given un caso de referencia con estrategia esperada "langgraph_agent"
When la corrida "triage_langgraph_agent" devuelve ese caso con "strategy" "heuristic_fallback"
Then la puntuación "domain_contract_and_strategy" de ese caso es 0
And el resumen de la corrida informa cuántos casos se resolvieron con el respaldo
And en la corrida "triage_rules_baseline", cuyas respuestas traen "strategy" "heuristic_baseline", "domain_contract_and_strategy" es 0 en todos los casos
```

> Nota: que la línea base puntúe 0 en esta métrica es intencional; la métrica responde "¿lo
> resolvió el agente cumpliendo el contrato?", y la comparación justa entre motores la dan
> `severity_exact_match` y `team_exact_match`.

### Escenario 6: El juez califica la justificación con el modelo configurado

```gherkin
Given la variable "GEMINI_JUDGE_MODEL" indica un modelo de juez
When se ejecuta la evaluación de triaje con juez
Then cada caso de ambas corridas recibe la puntuación "triage_rationale_quality" con valor "yes" o "no" y la explicación del juez, escrita antes del veredicto
And las instrucciones del juez le exigen responder "no" si la justificación menciona datos ausentes del reporte y de los incidentes similares recuperados, o si atribuye la severidad a palabras de urgencia como "hoy mismo"
And los parámetros de cada corrida registran el modelo de juez utilizado
And sin "GEMINI_JUDGE_MODEL" se usa y se registra el modelo de juez "gemini:/gemini-2.5-flash"
```

> Nota: que el juez aplique de verdad esos criterios se comprueba con la auditoría humana
> (Escenario 8), no con las pruebas offline.

### Escenario 7: Evaluación solo determinista cuando se omite el juez

```gherkin
Given se solicita la evaluación con la opción "--skip-judge"
When se ejecuta la evaluación de triaje
Then ninguna corrida contiene "triage_rationale_quality"
And los parámetros de cada corrida registran el juez como "skipped"
And no se realiza ninguna llamada al juez LLM
```

### Escenario 8: Concordancia del juez con el juicio humano

```gherkin
Given una ejecución con juez ya registrada cuyas 20 justificaciones (10 casos en cada corrida) tienen una calificación humana "yes" / "no"
When se genera el informe de concordancia de esa ejecución
Then el informe muestra el porcentaje de las 20 justificaciones en que "triage_rationale_quality" coincide con la calificación humana
And si la concordancia es menor que 80 %, el informe advierte que el juez no debe usarse como criterio de aceptación
```

### Escenario 9: Se rechaza ejecutar contra la base de datos operativa

```gherkin
Given la URL de la base de evaluación apunta a la base de datos operativa "incidentops"
When se ejecuta la evaluación de triaje
Then el comando termina con código de salida distinto de 0
And el mensaje de error indica que la base de evaluación es insegura
And no se inserta, modifica ni borra ningún incidente de la base operativa
And no se registra ninguna corrida en el experimento
```

### Escenario 10: Entorno de evaluación no disponible

```gherkin
Given el servidor de seguimiento de experimentos o la base de evaluación dedicada no responden
When se ejecuta la evaluación de triaje
Then el comando termina con código de salida distinto de 0
And el mensaje de error indica qué servicio no está disponible y cómo levantar el perfil "eval"
And no queda ninguna corrida parcial registrada
```

### Escenario 11: Falta la credencial del proveedor del agente

```gherkin
Given no está definida la variable "GEMINI_API_KEY"
When se ejecuta la evaluación de triaje
Then el comando termina con código de salida distinto de 0 antes de clasificar ningún caso
And el mensaje de error lista las variables de entorno faltantes
```

> Nota: sin credencial el agente respondería siempre con el respaldo determinista, y la corrida
> "del agente" mediría en realidad al motor por reglas; por eso se rechaza en lugar de degradar.

### Escenario 12: El conjunto de referencia es válido y cubre todas las severidades y equipos

```gherkin
Given el conjunto de referencia de triaje versionado
When se valida su estructura antes de ejecutar la evaluación
Then contiene exactamente 10 casos con identificadores únicos de "TRIAGE-01" a "TRIAGE-10"
And cada caso tiene texto del reporte, identificador evaluado, "severity", "recommended_team" y "expected_agent_strategy" igual a "langgraph_agent"
And las severidades esperadas incluyen "P0", "P1", "P2" y "P3"
And los equipos esperados incluyen "Backend-Core", "Platform-SRE", "Data-DBA" y "Security-IAM"
And si un caso trae una severidad o un equipo fuera de catálogo, la evaluación no arranca y el error nombra el caso y el campo
```

### Escenario 13: El juez se construye sin conexión con el modelo configurado

```gherkin
Given la variable "GEMINI_JUDGE_MODEL" vale "gemini-x-test" y no hay acceso a red ni credencial del proveedor
When se construye el juez "triage_rationale_quality" sin indicar un modelo
Then el juez queda configurado con el modelo "gemini:/gemini-x-test" y veredictos "yes" / "no"
And cuando se indica explícitamente el modelo "gemini-otro", el juez usa "gemini:/gemini-otro" aunque la variable exista
And sin "GEMINI_JUDGE_MODEL" ni modelo explícito, el juez usa "gemini:/gemini-2.5-flash"
And construir el juez no realiza ninguna llamada al proveedor LLM
```

---

## Casos Límite

| Situación | Comportamiento esperado |
|---|---|
| Caso del conjunto de referencia sin severidad o equipo esperados, o con valores fuera de catálogo | La evaluación no arranca; el error identifica el caso y el campo inválido. |
| Identificadores de caso duplicados en el conjunto de referencia | La evaluación no arranca; el error lista los identificadores repetidos. |
| Un caso basado en un incidente del historial se declara con un identificador evaluado distinto de su incidente de origen | La evaluación no arranca; el error indica que el agente podría recuperar la respuesta del propio caso. |
| El agente lanza una excepción en un caso concreto | El caso se puntúa con la respuesta de respaldo (`domain_contract_and_strategy` = 0); la corrida continúa con los demás casos. |
| La respuesta no trae alguno de los campos `severity`, `recommended_team` o `strategy` | El scorer que lo necesita puntúa 0 para ese caso y su explicación nombra el campo ausente; la corrida continúa. |
| El juez falla o agota su tiempo en un caso | Ese caso queda sin `triage_rationale_quality` y se informa como no calificado; no se cuenta como 0 ni detiene la corrida. |
| No existe ninguna ejecución auditada por una persona | El informe indica que no hay auditoría humana disponible en lugar de mostrar una concordancia de 0 % o 100 %, y el juez queda solo como dato informativo. |
| La auditoría humana está incompleta (menos de 20 justificaciones calificadas) | No se calcula la concordancia; el informe lista las justificaciones pendientes de calificar. |
| Ejecución repetida el mismo día | Cada ejecución crea corridas nuevas en el mismo experimento; las anteriores se conservan para comparación histórica. |

---

## Requisitos *(obligatorio)*

### Requisitos Funcionales

- **FR-001**: El sistema MUST proveer un conjunto de referencia de triaje versionado (Golden
  Dataset `evals/datasets/triage_golden.json`) con exactamente estos 10 casos etiquetados:

  | Caso | Origen | Situación de negocio | `severity` | `recommended_team` |
  |---|---|---|---|---|
  | `TRIAGE-01` | `INC-1001`, Semana 1 | HTTP 502 en el gateway de pagos con tarjeta | P0 | Backend-Core |
  | `TRIAGE-02` | `INC-1002`, Semana 1 | Cuenta personal bloqueada que pide acceso "hoy mismo" (trampa léxica) | P2 | Security-IAM |
  | `TRIAGE-03` | `INC-1003`, Semana 1 | Dashboard de reportes históricos tarda 4.5 s con más de 10 000 órdenes | P2 | Backend-Core |
  | `TRIAGE-04` | `INC-1004`, Semana 1 | Solicitud estética de cambiar el color del botón exportar CSV | P3 | Backend-Core |
  | `TRIAGE-05` | `INC-1005`, Semana 1 | PostgreSQL primario al 94 % de conexiones con timeouts | P1 | Data-DBA |
  | `TRIAGE-06` | `INC-1007` / Caso 4, Semana 3 | Fuga entre empresas al alterar `company_id` en la URL del PDF (IDOR, sin "urgente" ni "502") | P0 | Security-IAM |
  | `TRIAGE-07` | `INC-1010`, Semana 1 | Rotación programada del certificado TLS de staging (vence en 14 días) | P3 | Platform-SRE |
  | `TRIAGE-08` | Caso 2, Taller Semana 3 | Usuarios sin poder finalizar compras con tarjeta en checkout; facturación caída, sin "502" | P0 | Backend-Core |
  | `TRIAGE-09` | Caso 5, Taller Semana 3 | Sigue fallando el cobro en el carrito retail, mismo síntoma en checkout (depende de la similitud con el historial) | P0 | Backend-Core |
  | `TRIAGE-10` | Caso de borde nuevo | Controlador Ingress de Kubernetes en producción con timeouts en el 35 % de las peticiones a microservicios internos | P1 | Platform-SRE |

  Cada caso MUST declarar su **identificador evaluado**, que es el que reciben ambos motores:
  el incidente de origen para `TRIAGE-01`…`TRIAGE-07` (`INC-1001`, `INC-1002`, `INC-1003`,
  `INC-1004`, `INC-1005`, `INC-1007`, `INC-1010`) y el propio `TRIAGE-NN` para
  `TRIAGE-08`…`TRIAGE-10`. Así el agente nunca recupera del historial el mismo incidente que está
  clasificando, mientras que `TRIAGE-09` sí puede apoyarse en antecedentes reales como `INC-1001`.
- **FR-002**: Las expectativas de cada caso del conjunto de referencia MUST declarar a mano
  `severity`, `recommended_team` y `expected_agent_strategy` (siempre `"langgraph_agent"`), además
  de una categoría de caso; las expectativas MUST NOT derivarse de la salida de ninguno de los
  motores evaluados.
- **FR-003**: El sistema MUST validar el conjunto de referencia antes de clasificar (exactamente
  10 casos, campos obligatorios, valores dentro de catálogo, identificadores únicos, y cobertura
  de las 4 severidades `P0`…`P3` y de los 4 equipos válidos) y rechazar la ejecución si hay
  errores.
- **FR-004**: La evaluación MUST ejecutarse con un único runner, `evals/run_triage_eval.py`, que
  en este orden: (1) se conecta al servidor de seguimiento indicado por `MLFLOW_TRACKING_URI`
  (por defecto `http://localhost:5000`, el del perfil `eval`); (2) selecciona el experimento
  `incidentops-triage-evals`; (3) prepara el entorno aislado de `db-eval` con
  `prepare_eval_environment()` de `evals/seed_corpus.py`, que reinicia y siembra el corpus
  canónico sin tocar la base `db` de la aplicación; y (4) ejecuta sobre los mismos casos dos
  corridas nombradas:
  - `triage_rules_baseline`: el clasificador por reglas instanciado con la estrategia
    `"heuristic_baseline"` (parámetro `strategy` de su constructor actual).
  - `triage_langgraph_agent`: el agente de triaje LangGraph conectado al almacén semántico
    pgvector que apunta a `db-eval`.
- **FR-004a**: El runner MUST aceptar `--skip-judge` para una ejecución rápida solo con los
  scorers deterministas, y MUST NOT crear, modificar ni borrar ningún archivo dentro de `src/`:
  ambos motores se usan tal como están implementados hoy.
- **FR-005**: La evaluación MUST usar exactamente 4 scorers, definidos en
  `evals/scorers/triage_scorers.py`, que se aplican a ambas corridas por igual. Los tres
  deterministas devuelven por caso una retroalimentación con valor 1/0 (o verdadero/falso) y una
  explicación, y se promedian por corrida:
  1. `severity_exact_match(outputs, expectations)`: 1 solo si `outputs["severity"]` es igual a
     `expectations["severity"]`.
  2. `team_exact_match(outputs, expectations)`: 1 solo si `outputs["recommended_team"]` es igual a
     `expectations["recommended_team"]`.
  3. `domain_contract_and_strategy(outputs, expectations)`: 1 solo si `severity` está entre
     `P0`…`P3`, `recommended_team` es uno de los 4 equipos válidos (`Backend-Core`,
     `Platform-SRE`, `Data-DBA`, `Security-IAM`) y `outputs["strategy"]` es igual a
     `expectations["expected_agent_strategy"]` (`"langgraph_agent"`).
  4. `build_triage_rationale_judge(judge_model=None)`: construye el juez de FR-008.

  En los escenarios, «puntuación 1» equivale al valor `"yes"` y «puntuación 0» a `"no"`; el
  promedio por corrida cuenta `"yes"` como 1.
- **FR-006**: `domain_contract_and_strategy` MUST puntuar 0 tanto en las respuestas de la línea
  base heurística (`strategy` = `"heuristic_baseline"`) como en las degradaciones silenciosas del agente
  (`strategy` = `"heuristic_fallback"`), y su explicación MUST distinguir si el 0 se debe a un
  literal fuera de dominio o a la estrategia. La comparación de exactitud entre motores se hace
  con `severity_exact_match` y `team_exact_match`.
- **FR-007**: El sistema MUST informar en el resumen de la corrida del agente cuántos casos se
  resolvieron con `heuristic_fallback`.
- **FR-008**: Salvo que se solicite omitirlo, el sistema MUST calificar la justificación
  (`rationale`) de cada caso con un juez LLM llamado `triage_rationale_quality`, de veredicto
  `"yes"` / `"no"`, que escribe su razonamiento antes del veredicto. El modelo del juez es
  `gemini:/<modelo>`, donde `<modelo>` sale del argumento `judge_model`, si no de
  `GEMINI_JUDGE_MODEL`, y si no vale `gemini-2.5-flash`; el modelo usado (o `skipped`) MUST
  registrarse en los parámetros de cada corrida. El juez MUST responder `"yes"` solo si la
  justificación (a) se fundamenta exclusivamente en el reporte de entrada y en los incidentes
  similares recuperados, (b) no contiene datos inventados (alucinaciones) y (c) justifica de
  forma coherente la severidad y el equipo elegidos, entendiendo por coherente que cita el
  síntoma y el alcance del reporte y no basa la severidad en palabras de urgencia ("urgente",
  "hoy", "hoy mismo"). El juez MUST NOT considerar la clasificación esperada del caso (eso lo
  miden `severity_exact_match` y `team_exact_match`), y la auditoría humana (FR-009) MUST
  aplicar este mismo criterio.
- **FR-009**: El sistema MUST permitir registrar una calificación humana `"yes"` / `"no"`
  para cada una de las 20 justificaciones (10 casos × 2 corridas) de una ejecución con juez, y
  MUST informar para esa ejecución auditada el porcentaje de concordancia entre el juez y el
  juicio humano, advirtiendo cuando quede por debajo del 80 %. Las ejecuciones posteriores MUST
  mostrar la concordancia de la última auditoría completa e identificar a qué ejecución
  corresponde.
- **FR-010**: El sistema MUST mostrar al terminar un resumen comparativo de todas las métricas por
  corrida y MUST poder generar un informe legible con métricas, salidas estructuradas y
  justificaciones por caso.
- **FR-011**: El sistema MUST ejecutarse únicamente contra la base de evaluación dedicada del
  perfil `eval` y rechazar cualquier destino que corresponda a la base operativa, sin escribir en
  ella.
- **FR-012**: El sistema MUST terminar con código de salida distinto de 0 y un mensaje accionable,
  sin registrar corridas parciales, cuando falten variables de entorno obligatorias
  (`GEMINI_API_KEY`, `EVAL_DATABASE_URL`) o cuando el servidor de seguimiento o la base de
  evaluación no estén disponibles.
- **FR-013**: El sistema MUST registrar en cada corrida los parámetros necesarios para
  reproducirla: versión del conjunto de referencia, número de casos, motor evaluado, modelo del
  agente y modelo del juez.
- **FR-014**: La evaluación MUST NOT modificar el comportamiento del triaje productivo: los motores
  evaluados se usan tal como los exponen REST, CLI y MCP, sin cambios en `src/` (FR-004a).

### Requisitos No Funcionales

- **NFR-001**: Todo el código de evaluación MUST residir fuera del núcleo de negocio, y las capas
  de dominio, aplicación y adaptadores de entrada MUST NOT depender de la herramienta de
  evaluación (Constitución, Principios II, IV y VII).
- **NFR-002**: Las pruebas automatizadas de esta funcionalidad MUST ejecutarse 100 % offline, sin
  servidor de seguimiento, sin base de evaluación levantada, sin credenciales y sin llamadas reales
  al agente ni al juez (Constitución, Principio V).
- **NFR-003**: Cada escenario BDD de esta spec MUST tener exactamente una prueba de aceptación
  `test_bdd_*` correspondiente.
- **NFR-004**: Mensajes, informes y documentación MUST estar en español.

### Entidades Clave

- **Caso de referencia de triaje**: un reporte de incidente con identificador de caso
  (`TRIAGE-NN`), identificador evaluado (incidente de origen o el propio `TRIAGE-NN`, ver
  FR-001), incidente u origen de curso del que proviene, texto, severidad y equipo
  esperados y categoría de riesgo.
- **Auditoría humana**: calificaciones `"yes"` / `"no"` que una persona asigna a las 20
  justificaciones de una ejecución con juez concreta, con la fecha de la auditoría y la
  ejecución a la que pertenecen.
- **Conjunto de referencia**: colección versionada de casos de referencia; su versión se registra
  en cada corrida.
- **Corrida de evaluación**: ejecución de un motor (línea base o agente) sobre el conjunto de
  referencia, con sus parámetros, puntuaciones por caso y métricas promedio.
- **Puntuación por caso**: resultado de uno de los 4 scorers (`severity_exact_match`,
  `team_exact_match`, `domain_contract_and_strategy`, `triage_rationale_quality`) para un caso,
  con su valor (1/0 o `"yes"`/`"no"`) y su explicación.
- **Informe comparativo**: resumen de métricas por corrida, conteo de respaldos y concordancia del
  juez con el juicio humano.

---

## Criterios de Éxito *(obligatorio)*

### Resultados Medibles

- **SC-001**: Una persona del equipo obtiene la comparación completa de ambos motores sobre todo
  el conjunto de referencia con una sola ejecución, en menos de 5 minutos incluyendo el juez.
- **SC-002**: El 100 % de los casos del conjunto de referencia queda puntuado en ambas corridas
  para todas las métricas deterministas.
- **SC-003**: Dos ejecuciones consecutivas sin juez sobre el mismo conjunto de referencia producen
  métricas deterministas idénticas (diferencia 0).
- **SC-004**: Ninguna ejecución de evaluación inserta, modifica ni borra registros de la base
  operativa (0 cambios verificables antes y después).
- **SC-005**: La concordancia del juez con el juicio humano se informa en el 100 % de las
  ejecuciones con juez, calculada sobre las 20 justificaciones de la última auditoría completa, y
  el juez solo se usa como criterio de aceptación cuando esa concordancia es de al menos 80 %
  (16 de 20).
- **SC-006**: La suite de pruebas de aceptación de esta funcionalidad pasa sin acceso a red y cubre
  el 100 % de los escenarios BDD.

---

## Supuestos

- El conjunto de referencia son los 10 casos fijados en FR-001: siete toman el texto de
  `data/sample_incidents.json`, dos los reportes del Taller de Semana 3 y uno es nuevo. Sus
  etiquetas están escritas a mano según las reglas de dominio de la Constitución; las de
  `TRIAGE-01`…`TRIAGE-08` coinciden hoy con el motor por reglas, y `TRIAGE-09` (P3 por reglas) y
  `TRIAGE-10` (P2 / Backend-Core por reglas) son los casos donde se espera la diferencia entre
  motores (research.md, Decisión 9).
- El agente evaluado recupera incidentes similares del corpus canónico que
  `prepare_eval_environment()` siembra en `db-eval` al inicio de cada ejecución (8 incidentes;
  `INC-1006` e `INC-1008` quedan fuera), el mismo que usa la evaluación de duplicados; nunca de
  la base operativa. Como ese paso reinicia `db-eval`, dos ejecuciones no comparten estado.
- El servidor local de seguimiento de experimentos es el definido en ADR-007 (perfil `eval`); su
  ausencia es un error de entorno, no un caso a degradar.
- `triage_rationale_quality` usa la misma escala que la auditoría humana (`"yes"` / `"no"`) y se
  promedia por corrida como proporción de justificaciones con `"yes"`.
- Que la línea base puntúe 0 en `domain_contract_and_strategy` es esperado y no indica un fallo
  del motor por reglas; esa métrica solo es informativa para la corrida del agente.
- La auditoría humana periódica consiste en volver a calificar las 20 justificaciones de una
  ejecución reciente cuando cambie el prompt o el modelo del agente o del juez; basta con
  registrar las calificaciones en un archivo versionado, y una interfaz gráfica para capturarlas
  queda fuera de alcance.
- Quedan fuera de alcance: evaluar la detección de duplicados (ya cubierta por su propio arnés),
  umbrales automáticos que bloqueen integraciones, y comparar modelos de agente distintos en una
  misma ejecución.
