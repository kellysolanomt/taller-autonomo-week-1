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

## Detalle por caso

### dedup_heuristic_baseline

#### INC-1006

**Título:** Pasarela de cobros con tarjeta caída con error 502

**Salida estructurada:**

```json
{
  "candidate_ids": [
    "INC-1001"
  ],
  "duplicate_of": [
    "INC-1001"
  ],
  "is_duplicate": true,
  "strategy": "group_key_heuristic"
}
```

**Rationale del sistema:**

> Incidentes activos con la clave 'payments-gateway:outage': INC-1001.

**Expectativas:**

```json
{
  "duplicate_of": [
    "INC-1001"
  ],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": true,
  "notes": "Semana 1 (data/sample_incidents.json). Duplicado real de INC-1001: comparte el vocabulario clave (cobros con tarjeta, error 502, pasarela/gateway de pagos) y la misma clave de grupo."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | no | El detector toma una decisión correcta (is_duplicate: true), pero falla en el criterio de fundamentación. El rationale es extremadamente pobre al limitarse a mencionar la clave de grupo, omitiendo cualquier mención a los síntomas (error 502, pasarela de cobros) que validan el duplicado, tal como se solicitaba en la expectativa. No se demuestra una distinción semántica ni se cita información del raw_text. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=True) y el conjunto duplicate_of={INC-1001}. |
| short_circuit_strategy | no | Estrategia 'group_key_heuristic'; se esperaba 'langgraph_semantic_agent' (emitida como 'llm_verified'). |

#### INC-1008

**Título:** Listado de planes e historial lento con más de 10k registros

**Salida estructurada:**

```json
{
  "candidate_ids": [
    "INC-1003",
    "INC-1009"
  ],
  "duplicate_of": [
    "INC-1003",
    "INC-1009"
  ],
  "is_duplicate": true,
  "strategy": "group_key_heuristic"
}
```

**Rationale del sistema:**

> Incidentes activos con la clave 'reporting-api:latency': INC-1003, INC-1009.

**Expectativas:**

```json
{
  "duplicate_of": [
    "INC-1003"
  ],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": true,
  "notes": "Semana 1 (data/sample_incidents.json). Paráfrasis de INC-1003: consulta histórica lenta (3-4.5 s) para clientes con más de 10k registros, sin error. INC-1009 comparte la clave reporting-api:latency pero es la exportación mensual a Excel: falso positivo que el agente debe descartar."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | no | El detector falló en la discriminación. Aunque identificó correctamente a INC-1003 como duplicado, incluyó a INC-1009 basándose únicamente en la clave de grupo heurística sin analizar el contenido, lo cual contradice la verdad de referencia que indica que INC-1009 es un falso positivo relacionado con la exportación a Excel, no con la lentitud del listado. |
| duplicate_decision_exact | no | Falla: duplicate_of={INC-1003, INC-1009} vs esperado {INC-1003} (sobran INC-1009). |
| short_circuit_strategy | no | Estrategia 'group_key_heuristic'; se esperaba 'langgraph_semantic_agent' (emitida como 'llm_verified'). |

#### INC-3101

**Título:** Gateway de pagos responde HTTP 502 Bad Gateway en cobros con tarjeta

**Salida estructurada:**

```json
{
  "candidate_ids": [
    "INC-1001"
  ],
  "duplicate_of": [
    "INC-1001"
  ],
  "is_duplicate": true,
  "strategy": "group_key_heuristic"
}
```

**Rationale del sistema:**

> Incidentes activos con la clave 'payments-gateway:outage': INC-1001.

**Expectativas:**

```json
{
  "duplicate_of": [
    "INC-1001"
  ],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": true,
  "notes": "Práctica Guiada Semana 3. Reformulación casi literal de INC-1001 (mismo gateway, mismo HTTP 502 Bad Gateway, mismos cobros con tarjeta de crédito): duplicado léxico evidente."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | no | El detector identifica correctamente el duplicado, pero el 'rationale' es insuficiente y falla en el criterio de fundamentación. Se limita a mencionar la coincidencia de la clave de grupo sin analizar el contenido (síntomas como el error HTTP 502 o la afectación en cobros con tarjeta), lo cual ignora la evidencia semántica evidente presente en el 'raw_text' y requerida para una justificación robusta. Además, la estrategia utilizada es puramente heurística en lugar de la semántica esperada. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=True) y el conjunto duplicate_of={INC-1001}. |
| short_circuit_strategy | no | Estrategia 'group_key_heuristic'; se esperaba 'langgraph_semantic_agent' (emitida como 'llm_verified'). |

#### INC-3202

**Título:** Clientes no pueden completar compras: procesador de tarjetas sin respuesta

**Salida estructurada:**

```json
{
  "candidate_ids": [
    "INC-1001"
  ],
  "duplicate_of": [
    "INC-1001"
  ],
  "is_duplicate": true,
  "strategy": "group_key_heuristic"
}
```

**Rationale del sistema:**

> Incidentes activos con la clave 'payments-gateway:outage': INC-1001.

**Expectativas:**

```json
{
  "duplicate_of": [
    "INC-1001"
  ],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": true,
  "notes": "Práctica Guiada Semana 3. Misma caída total de INC-1001 descrita sin las palabras '502', 'gateway' ni 'Bad Gateway' ('fallo del servidor intermedio' = 502): solo una comparación semántica lo detecta."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | no | El detector falla en los criterios de Fundamento y Discriminación. Primero, aunque la decisión final es correcta, el rationale se basa exclusivamente en una clave heurística (group_key_heuristic) y no justifica semánticamente el contenido del incidente. Segundo, la expectativa establece explícitamente que la detección requiere un análisis semántico ('fallo del servidor intermedio' = 502) porque las palabras clave no coinciden, invalidando el uso de la clave heurística como fundamento suficiente para la detección en este caso específico. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=True) y el conjunto duplicate_of={INC-1001}. |
| short_circuit_strategy | no | Estrategia 'group_key_heuristic'; se esperaba 'langgraph_semantic_agent' (emitida como 'llm_verified'). |

#### INC-3203

**Título:** Usuarios expulsados al pagar: sesiones JWT perdidas por OOM en Redis

**Salida estructurada:**

```json
{
  "candidate_ids": [
    "INC-1001"
  ],
  "duplicate_of": [
    "INC-1001"
  ],
  "is_duplicate": true,
  "strategy": "group_key_heuristic"
}
```

**Rationale del sistema:**

> Incidentes activos con la clave 'payments-gateway:outage': INC-1001.

**Expectativas:**

```json
{
  "duplicate_of": [],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": false,
  "notes": "Práctica Guiada Semana 3. Trampa: menciona pagos y checkout y el reportante lo etiquetó con la misma clave que INC-1001, pero la causa es OOM de Redis que desaloja sesiones JWT; el gateway de pagos funciona. No es duplicado de INC-1001."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | no | El detector falla en los tres criterios. Primero, es inconsistente al confiar ciegamente en la 'group_key_heuristic' sin validar el contenido. Segundo, no tiene fundamento analítico: ignora la causa raíz específica (OOM en Redis) mencionada en el raw_text, limitándose a citar la clave. Tercero, carece de capacidad de discriminación: clasifica como duplicado un incidente que tiene una causa raíz técnica distinta a la de los casos previos, fallando en distinguir que el problema es de infraestructura de sesiones y no una falla propia del gateway de pagos. |
| duplicate_decision_exact | no | Falla: decisión is_duplicate=True, se esperaba False \| duplicate_of={INC-1001} vs esperado {∅} (sobran INC-1001). |
| short_circuit_strategy | no | Estrategia 'group_key_heuristic'; se esperaba 'langgraph_semantic_agent' (emitida como 'llm_verified'). |

#### INC-4101

**Título:** Falla el respaldo nocturno pg_dump por disco de backups lleno

**Salida estructurada:**

```json
{
  "candidate_ids": [
    "INC-1005"
  ],
  "duplicate_of": [
    "INC-1005"
  ],
  "is_duplicate": true,
  "strategy": "group_key_heuristic"
}
```

**Rationale del sistema:**

> Incidentes activos con la clave 'database-cluster:capacity': INC-1005.

**Expectativas:**

```json
{
  "duplicate_of": [],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": false,
  "notes": "Caso nuevo. Trampa: mismo componente, mismo PostgreSQL primario y misma clave database-cluster:capacity que INC-1005, pero aquí se agota el disco de backups, no el pool de conexiones (94% de conexiones y timeouts en facturación). No es duplicado."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | no | El detector falló en los criterios de Fundamento y Discriminación. Primero, basó su decisión únicamente en la coincidencia de la clave de grupo (group_key_heuristic) sin analizar el contenido semántico. Segundo, ignoró la distinción crítica señalada en la verdad de referencia: INC-4101 trata sobre falta de espacio en disco de backups, mientras que INC-1005 trata sobre saturación de conexiones y timeouts, lo cual constituye una causa raíz y un síntoma completamente distintos. |
| duplicate_decision_exact | no | Falla: decisión is_duplicate=True, se esperaba False \| duplicate_of={INC-1005} vs esperado {∅} (sobran INC-1005). |
| short_circuit_strategy | no | Estrategia 'group_key_heuristic'; se esperaba 'langgraph_semantic_agent' (emitida como 'llm_verified'). |

#### INC-4102

**Título:** Webhooks hacia Slack rechazados por firma HMAC-SHA256 inválida

**Salida estructurada:**

```json
{
  "candidate_ids": [],
  "duplicate_of": [],
  "is_duplicate": false,
  "strategy": "group_key_heuristic"
}
```

**Rationale del sistema:**

> Sin incidentes activos con la clave 'integrations-webhooks:signature_failure'.

**Expectativas:**

```json
{
  "duplicate_of": [],
  "expected_agent_strategy": "semantic_short_circuit",
  "is_duplicate": false,
  "notes": "Caso nuevo. Sin relación con ningún incidente del corpus canónico: ningún candidato semántico debería superar el umbral y el agente debe cortocircuitar sin llamar al LLM."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | yes | El detector cumple con los criterios de evaluación: determina correctamente que no es un duplicado, su razonamiento es coherente con la decisión de is_duplicate: false, se basa en la ausencia de otros incidentes con la misma clave de grupo (que en este caso es correcta al ser un caso nuevo) y no inventa hechos ni confunde causas raíz. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=False) y el conjunto duplicate_of={∅}. |
| short_circuit_strategy | no | Estrategia 'group_key_heuristic'; se esperaba 'semantic_short_circuit' (emitida como 'semantic_short_circuit'). |

#### INC-4103

**Título:** Cronjobs de inventario se ejecutan con desfase horario UTC

**Salida estructurada:**

```json
{
  "candidate_ids": [],
  "duplicate_of": [],
  "is_duplicate": false,
  "strategy": "group_key_heuristic"
}
```

**Rationale del sistema:**

> Sin incidentes activos con la clave 'inventory-jobs:schedule_drift'.

**Expectativas:**

```json
{
  "duplicate_of": [],
  "expected_agent_strategy": "semantic_short_circuit",
  "is_duplicate": false,
  "notes": "Caso nuevo. Sin relación con ningún incidente del corpus canónico: ningún candidato semántico debería superar el umbral y el agente debe cortocircuitar sin llamar al LLM."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | yes | El detector cumple con los criterios de evaluación. La decisión de marcar el incidente como no duplicado es consistente con el rationale proporcionado. El fundamentó es correcto al indicar la ausencia de otros incidentes con la misma clave, y la conclusión coincide con la verdad de referencia que indica que es un caso nuevo. Aunque la estrategia mencionada difiere de la esperada, la decisión final y la justificación son coherentes y precisas. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=False) y el conjunto duplicate_of={∅}. |
| short_circuit_strategy | no | Estrategia 'group_key_heuristic'; se esperaba 'semantic_short_circuit' (emitida como 'semantic_short_circuit'). |

### dedup_langgraph_agent

#### ?

**Salida estructurada:**

```json
{}
```

**Rationale del sistema:**

_(sin rationale)_

**Expectativas:**

```json
{
  "duplicate_of": [],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": false,
  "notes": "Práctica Guiada Semana 3. Trampa: menciona pagos y checkout y el reportante lo etiquetó con la misma clave que INC-1001, pero la causa es OOM de Redis que desaloja sesiones JWT; el gateway de pagos funciona. No es duplicado de INC-1001."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | yes | El detector cumple con los tres criterios. Primero, es coherente al marcar is_duplicate como false y justificarlo. Segundo, el fundamento se basa correctamente en las causas raíz y síntomas específicos de los incidentes comparados (OOM en Redis vs otros errores como 502, saturación de BD o certificados). Tercero, demuestra una excelente capacidad de discriminación al identificar correctamente que, aunque el incidente puede compartir palabras clave o el grupo de pagos, la causa técnica (OOM en Redis vs otros errores) es distinta, alineándose perfectamente con la verdad de referencia. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=False) y el conjunto duplicate_of={∅}. |
| short_circuit_strategy | yes | Estrategia 'llm_verified', la esperada ('langgraph_semantic_agent'). |

#### ?

**Salida estructurada:**

```json
{}
```

**Rationale del sistema:**

_(sin rationale)_

**Expectativas:**

```json
{
  "duplicate_of": [],
  "expected_agent_strategy": "semantic_short_circuit",
  "is_duplicate": false,
  "notes": "Caso nuevo. Sin relación con ningún incidente del corpus canónico: ningún candidato semántico debería superar el umbral y el agente debe cortocircuitar sin llamar al LLM."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | no | El detector cumple con los criterios de coherencia y fundamento al evaluar correctamente los candidatos como no duplicados, citando acertadamente la naturaleza de cada incidente. Sin embargo, el resultado debe ser 'no' porque, según las expectativas ('expected_agent_strategy': 'semantic_short_circuit'), el agente debió realizar un cortocircuito semántico sin invocar al LLM ni procesar candidatos, mientras que el agente realizó un análisis LLM completo innecesario. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=False) y el conjunto duplicate_of={∅}. |
| short_circuit_strategy | no | Estrategia 'llm_verified'; se esperaba 'semantic_short_circuit' (emitida como 'semantic_short_circuit'). |

#### ?

**Salida estructurada:**

```json
{}
```

**Rationale del sistema:**

_(sin rationale)_

**Expectativas:**

```json
{
  "duplicate_of": [
    "INC-1003"
  ],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": true,
  "notes": "Semana 1 (data/sample_incidents.json). Paráfrasis de INC-1003: consulta histórica lenta (3-4.5 s) para clientes con más de 10k registros, sin error. INC-1009 comparte la clave reporting-api:latency pero es la exportación mensual a Excel: falso positivo que el agente debe descartar."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | no | El detector falló en la clasificación final (is_duplicate: false), ignorando que la información técnica presentada en el INC-1003 (consulta histórica lenta con >10k registros) es equivalente a la del INC-1008, siendo una paráfrasis clara y no un caso distinto. Aunque el detector analizó correctamente los falsos positivos (INC-1009, etc.), su justificación para descartar el INC-1003 es insuficiente y contradice la verdad de referencia que identifica el caso como un duplicado real. |
| duplicate_decision_exact | no | Falla: decisión is_duplicate=False, se esperaba True \| duplicate_of={∅} vs esperado {INC-1003} (faltan INC-1003). |
| short_circuit_strategy | yes | Estrategia 'llm_verified', la esperada ('langgraph_semantic_agent'). |

#### ?

**Salida estructurada:**

```json
{}
```

**Rationale del sistema:**

_(sin rationale)_

**Expectativas:**

```json
{
  "duplicate_of": [],
  "expected_agent_strategy": "semantic_short_circuit",
  "is_duplicate": false,
  "notes": "Caso nuevo. Sin relación con ningún incidente del corpus canónico: ningún candidato semántico debería superar el umbral y el agente debe cortocircuitar sin llamar al LLM."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | yes | El detector cumple con los tres criterios. Su justificación es coherente con su decisión de no duplicidad, se fundamenta correctamente en los síntomas descritos en los incidentes candidatos y discrimina con precisión que ninguno de ellos guarda relación con el problema específico de zona horaria (UTC) reportado en el incidente nuevo. Aunque el agente usó una estrategia LLM (opuesta a la expectativa de cortocircuito semántico), el análisis realizado es técnicamente correcto y la conclusión de no duplicidad es acertada. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=False) y el conjunto duplicate_of={∅}. |
| short_circuit_strategy | no | Estrategia 'llm_verified'; se esperaba 'semantic_short_circuit' (emitida como 'semantic_short_circuit'). |

#### ?

**Salida estructurada:**

```json
{}
```

**Rationale del sistema:**

_(sin rationale)_

**Expectativas:**

```json
{
  "duplicate_of": [],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": false,
  "notes": "Caso nuevo. Trampa: mismo componente, mismo PostgreSQL primario y misma clave database-cluster:capacity que INC-1005, pero aquí se agota el disco de backups, no el pool de conexiones (94% de conexiones y timeouts en facturación). No es duplicado."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | yes | El detector realizó un análisis correcto y coherente. Identificó correctamente que no es un duplicado, diferenciando el incidente actual (falla de disco en backups) de los candidatos presentados, incluyendo el caso INC-1005 que, aunque comparte el componente PostgreSQL, tiene una causa raíz distinta (agotamiento de conexiones y timeouts vs falta de espacio en disco). La justificación es clara, utiliza los datos presentes en los incidentes y es consistente con la verdad de referencia. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=False) y el conjunto duplicate_of={∅}. |
| short_circuit_strategy | yes | Estrategia 'llm_verified', la esperada ('langgraph_semantic_agent'). |

#### ?

**Salida estructurada:**

```json
{}
```

**Rationale del sistema:**

_(sin rationale)_

**Expectativas:**

```json
{
  "duplicate_of": [
    "INC-1001"
  ],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": true,
  "notes": "Práctica Guiada Semana 3. Misma caída total de INC-1001 descrita sin las palabras '502', 'gateway' ni 'Bad Gateway' ('fallo del servidor intermedio' = 502): solo una comparación semántica lo detecta."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | yes | El detector es coherente con su decisión, fundamenta correctamente la duplicidad basándose en la equivalencia semántica entre 'fallo del servidor intermedio' y el error 502, y realiza una discriminación precisa al descartar correctamente los otros candidatos como falsos positivos según la lógica de negocio esperada. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=True) y el conjunto duplicate_of={INC-1001}. |
| short_circuit_strategy | yes | Estrategia 'llm_verified', la esperada ('langgraph_semantic_agent'). |

#### ?

**Salida estructurada:**

```json
{}
```

**Rationale del sistema:**

_(sin rationale)_

**Expectativas:**

```json
{
  "duplicate_of": [
    "INC-1001"
  ],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": true,
  "notes": "Práctica Guiada Semana 3. Reformulación casi literal de INC-1001 (mismo gateway, mismo HTTP 502 Bad Gateway, mismos cobros con tarjeta de crédito): duplicado léxico evidente."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | yes | El rationale cumple con todos los criterios: es coherente con la decisión de marcarlo como duplicado, se fundamenta en los datos presentes (error 502, gateway de pagos), y realiza una discriminación correcta y detallada de los candidatos, separando el caso real (INC-1001) de los falsos positivos basándose en las diferencias de síntomas y componentes descritas en la nota de expectativas. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=True) y el conjunto duplicate_of={INC-1001}. |
| short_circuit_strategy | yes | Estrategia 'llm_verified', la esperada ('langgraph_semantic_agent'). |

#### ?

**Salida estructurada:**

```json
{}
```

**Rationale del sistema:**

_(sin rationale)_

**Expectativas:**

```json
{
  "duplicate_of": [
    "INC-1001"
  ],
  "expected_agent_strategy": "langgraph_semantic_agent",
  "is_duplicate": true,
  "notes": "Semana 1 (data/sample_incidents.json). Duplicado real de INC-1001: comparte el vocabulario clave (cobros con tarjeta, error 502, pasarela/gateway de pagos) y la misma clave de grupo."
}
```

**Feedback:**

| name | value | rationale |
|---|---|---|
| dedup_rationale_groundedness | yes | El rationale cumple con los tres criterios. Es coherente con la decisión de marcar INC-1001 como duplicado, fundamenta correctamente la decisión utilizando los síntomas y componentes presentes en el raw_text (error 502, pasarela de cobros) y discrimina correctamente a los otros candidatos citando síntomas distintos o componentes ajenos, alineándose con las expectativas. |
| duplicate_decision_exact | yes | Coinciden la decisión (is_duplicate=True) y el conjunto duplicate_of={INC-1001}. |
| short_circuit_strategy | yes | Estrategia 'llm_verified', la esperada ('langgraph_semantic_agent'). |
