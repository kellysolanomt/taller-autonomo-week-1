# Especificación de Funcionalidad: Agente de triaje con recuperación semántica y fallback determinista

**Rama de funcionalidad**: `005-langgraph-triage-agent`

**Creada**: 2026-12-01

**Estado**: Borrador

**Entrada**: Descripción del usuario: "Redactar la spec 005 en lenguaje de negocio (skill bdd-acceptance) y fijar con clarify: campos enriquecidos `strategy` y `similar_incident_ids` en las respuestas HTTP/CLI/MCP, compatibilidad hacia atrás con Semana 2 y Práctica Guiada de Semana 3, recuperación semántica como contexto (sin playbooks), fallback determinista estricto y validación de entradas."

> Materializa la decisión de **ADR-006** (agente de triaje detrás de un puerto, con el motor
> determinista como línea base y fallback). Las fronteras hexagonales y la paridad REST/CLI/MCP
> de ADR-003 permanecen vigentes.

## Escenarios de Usuario y Pruebas *(obligatorio)*

### Historia de Usuario 1 - Triaje enriquecido con el historial de incidentes (Prioridad: P1)

Como persona de guardia, quiero que el triaje de un reporte se apoye en incidentes parecidos ya
registrados (abiertos y resueltos) para que `component`, `recommended_team` y `duplicate_group_key`
sean coherentes con lo que el equipo ya vio, incluso si el reporte está parafraseado.

**Por qué esta prioridad**: Es el valor central del feature; sin ella no hay diferencia con el
triaje por reglas literales.

**Prueba independiente**: Con un historial que contiene un incidente similar, enviar un reporte
parafraseado y verificar la clasificación, la estrategia usada y los identificadores de referencia.

**Escenarios de Aceptación**: ver Escenarios BDD 1 y 2.

---

### Historia de Usuario 2 - El triaje nunca se queda sin respuesta (Prioridad: P1)

Como persona de guardia, quiero que, si el agente no está disponible o responde algo inválido, el
sistema clasifique igualmente con las reglas deterministas y me indique que usó ese respaldo.

**Por qué esta prioridad**: ADR-006 exige disponibilidad sin conexión o sin cuota.

**Prueba independiente**: Quitar la credencial del proveedor, o simular error/timeout/salida
inválida, y verificar que la respuesta sigue siendo un triaje válido con `strategy="heuristic_fallback"`.

**Escenarios de Aceptación**: ver Escenarios BDD 3, 4, 5 y 6.

---

### Historia de Usuario 3 - Mismo contrato en los tres canales y sin romper lo existente (Prioridad: P2)

Como integrador, quiero que REST, CLI y MCP devuelvan los mismos campos nuevos y que los contratos
previos sigan funcionando sin cambios.

**Por qué esta prioridad**: Protege a los consumidores existentes de Semana 2 y Semana 3.

**Prueba independiente**: Ejecutar el mismo reporte por los tres canales y comparar; ejecutar la
suite existente sin modificaciones.

**Escenarios de Aceptación**: ver Escenarios BDD 7, 8 y 9.

---

## Escenarios BDD *(obligatorio)*

### Escenario 1: Reporte parafraseado clasificado con apoyo del historial

```gherkin
Given el historial contiene un incidente similar ya registrado de "payments-gateway"
And el agente de clasificación está disponible
When se envía el reporte de triaje con el texto "caída total de cobros en checkout", sin "502" ni "urgente"
Then la respuesta es 200 OK
And "severity" es "P0"
And "component" es "payments-gateway"
And "recommended_team" es "Backend-Core"
And "strategy" es "langgraph_agent"
And "similar_incident_ids" contiene el identificador del incidente similar
```

> Nota: el texto no usa números de error ni palabras de urgencia; la severidad sale del
> síntoma (caída total de cobros) y su alcance, nunca de términos como "urgente".

### Escenario 2: El historial consultado incluye incidentes abiertos y resueltos

```gherkin
Given el historial contiene un incidente similar abierto y otro similar ya resuelto
When se envía el reporte de triaje
Then "similar_incident_ids" contiene ambos identificadores
And contiene como máximo 3 identificadores
```

> Nota: se consideran similares los incidentes con similitud igual o superior a 0.45; a lo sumo
> 3. Se incluyen resueltos porque su resolución es referencia útil para la clasificación.

### Escenario 3: Sin incidentes similares o con búsqueda fallida el triaje continúa

```gherkin
Given el historial no contiene incidentes similares al reporte
When se envía el reporte de triaje
Then la respuesta es 200 OK
And "strategy" es "langgraph_agent"
And "similar_incident_ids" es una lista vacía
```

```gherkin
Given la búsqueda de incidentes similares no está disponible
When se envía el reporte de triaje
Then la respuesta es 200 OK
And "severity", "component", "recommended_team" y "duplicate_group_key" están presentes
And "similar_incident_ids" es una lista vacía
```

> Nota: son dos situaciones de un mismo comportamiento ("no abortar"); en las pruebas se
> mapean a una función por bloque gherkin (3a y 3b).

### Escenario 4: Sin credencial del proveedor se usa el respaldo determinista

```gherkin
Given no hay credencial configurada para el proveedor de modelos
When se envía el reporte de triaje
Then la respuesta es 200 OK
And "strategy" es "heuristic_fallback"
And "severity", "component" y "recommended_team" coinciden con el triaje por reglas deterministas
```

### Escenario 5: Error o tiempo agotado del proveedor activa el respaldo

```gherkin
Given el proveedor de modelos responde con error o excede el tiempo de espera
And la búsqueda de incidentes similares sí devolvió resultados
When se envía el reporte de triaje
Then la respuesta es 200 OK
And "strategy" es "heuristic_fallback"
And "similar_incident_ids" conserva los identificadores ya recuperados (máximo 3)
```

### Escenario 6: Salida del agente fuera de los valores válidos activa el respaldo

```gherkin
Given el agente propone una "severity" o un "recommended_team" que no pertenece a los valores válidos
When se envía el reporte de triaje
Then la respuesta es 200 OK
And "strategy" es "heuristic_fallback"
And "severity" y "recommended_team" son valores válidos
```

> Nota: valores válidos de `severity`: `P0`..`P3`; de `recommended_team`: los equipos ya
> definidos en el contrato de H001.

### Escenario 7: Entradas vacías se rechazan igual que antes

```gherkin
Given un reporte con "incident_id" vacío o solo espacios, o "raw_text" vacío o solo espacios
When se envía el reporte de triaje
Then la respuesta es 422 Unprocessable Entity
And no se consulta el historial ni el proveedor de modelos
```

```gherkin
Given un reporte con "incident_id" o "raw_text" vacío o solo espacios
When se ejecuta el comando de triaje
Then el proceso termina con código de salida 1
And se imprime un mensaje {"error": ...} en stderr
```

```gherkin
Given un reporte con "incident_id" o "raw_text" vacío o solo espacios
When se invoca la herramienta de triaje del canal MCP
Then se devuelve un error controlado con "error" y "code" 400
```

### Escenario 8: Paridad de los campos nuevos en REST, CLI y MCP

```gherkin
Given el mismo reporte y el mismo historial
When se envía a POST /api/v1/incidents/triage, se ejecuta el comando "triage" y se invocan las herramientas MCP "triage_incident" y "create_incident"
Then los cuatro devuelven los mismos valores de "strategy" y "similar_incident_ids"
And "similar_incident_ids" es una lista JSON en todos
```

> Nota: los tres canales comparten un único caso de uso de triaje; ninguno tiene lógica propia.

### Escenario 9: Compatibilidad hacia atrás

```gherkin
Given un consumidor que solo lee los campos de contrato previos
When se envía un reporte de triaje
Then "incident_id", "severity", "component", "rationale", "recommended_team" y "duplicate_group_key" siguen presentes con el mismo significado
And los campos nuevos solo se añaden, sin renombrar ni eliminar ninguno
```

## Casos Límite

| Caso | Comportamiento esperado |
|------|-------------------------|
| Más de 3 incidentes por encima del umbral | Se devuelven solo los 3 más similares. |
| El propio reporte ya está en el historial | Se excluye su propio `incident_id` de `similar_incident_ids`. |
| Servicio sin agente cableado | `strategy="heuristic"` (el agente nunca se intentó); `"heuristic_fallback"` queda reservado para el agente intentado que falló. |
| Repetir el mismo reporte con el agente caído | Misma respuesta determinista en cada llamada. |

## Requisitos *(obligatorio)*

### Requisitos Funcionales

- **FR-001**: La respuesta de triaje DEBE incluir `strategy` (`"langgraph_agent"` o
  `"heuristic_fallback"`; el valor `"heuristic"` es el default de dominio y se devuelve cuando
  no hay agente cableado, es decir, el agente nunca se intentó) y
  `similar_incident_ids` (lista de a lo sumo 3 identificadores; tupla en dominio, lista en JSON),
  en REST, CLI y MCP, incluida la parte de triaje de la respuesta de `create_incident`.
- **FR-002**: Antes de clasificar, el agente DEBE consultar el historial mediante un paso dedicado
  `retrieve_similar_incidents` sobre `IncidentSemanticSearchPort`, con `only_open=False`,
  `limit=3`, `min_similarity=0.45` y `exclude_incident_id` igual al `incident_id` del reporte,
  usando los resultados como referencia para `component`,
  `recommended_team` y `duplicate_group_key`.
- **FR-003**: Si la búsqueda semántica devuelve vacío o falla, el agente DEBE continuar
  clasificando con el texto del reporte, sin abortar.
- **FR-004**: Si falta `GEMINI_API_KEY`, el proveedor devuelve error o excede el tiempo de espera,
  o el resultado del grafo cae fuera de los literales válidos (`SeverityLevel`, `TeamName`),
  (el tiempo de espera por defecto es de 10 segundos, configurable por variable de entorno),
  `LangGraphTriageAgent` DEBE invocar `RuleBasedTriageClassifier` (`classify_incident_report`) y
  devolver `strategy="heuristic_fallback"`.
- **FR-005**: `IncidentService.triage_incident` DEBE seguir siendo el único lugar donde se valida
  la forma de la solicitud: `incident_id` o `raw_text` vacíos o solo espacios se rechazan (422 en
  API, salida 1 en CLI, error controlado 400 en MCP) antes de usar el agente.
- **FR-006**: Los contratos de Semana 2 y de la Práctica Guiada de Semana 3 DEBEN seguir
  funcionando; las pruebas existentes NO DEBEN modificarse para pasar.
- **FR-007**: El dominio y la aplicación NO DEBEN importar LangGraph ni el SDK del proveedor; el
  agente vive en un adaptador de salida y se cablea en la fábrica (ADR-003/ADR-006).

### Requisitos No Funcionales

- **RNF-001 (Determinismo de pruebas)**: Las pruebas de aceptación DEBEN usar dobles de prueba del
  proveedor y de la búsqueda; ninguna depende de red ni de cuota.
- **RNF-002 (Disponibilidad)**: El triaje DEBE responder aun sin conexión o sin cuota LLM.
- **RNF-003 (Sin reloj)**: Ni dominio ni aplicación leen el reloj del sistema.

### Entidades Clave

- **Resultado de triaje**: `severity`, `component`, `recommended_team`, `duplicate_group_key`,
  `rationale` y los campos nuevos `strategy` y `similar_incident_ids`.
- **Incidente similar**: referencia al historial (abierto o resuelto) recuperada por similitud;
  aquí solo se expone su identificador.

## Criterios de Éxito *(obligatorio)*

- **SC-001**: El 100 % de las solicitudes válidas recibe un triaje válido, con o sin agente.
- **SC-002**: Toda respuesta indica qué estrategia la produjo.
- **SC-003**: La suite de pruebas existente pasa sin cambios tras añadir el feature.
- **SC-004**: Los tres canales devuelven resultados idénticos para el mismo reporte e historial.

## Supuestos

- Los playbooks quedan fuera de alcance: la recuperación semántica solo aporta contexto de
  clasificación.
- El proveedor de modelos es Gemini (`GEMINI_API_KEY`, `GEMINI_MODEL`), como en el detector de
  duplicados existente.
- Sin autenticación adicional en los endpoints, consistente con H001-H004.

## Clarifications

### Session 2026-12-01

- Q: ¿Qué `strategy` se devuelve cuando se triaja solo con reglas, sin haber intentado el agente? → A: `"heuristic"` (default de dominio) cuando no hay agente cableado; `"heuristic_fallback"` solo si el agente se intentó y falló.
- Q: ¿Qué contiene `similar_incident_ids` si el agente cae al respaldo habiendo recuperado incidentes similares? → A: Conserva los IDs ya recuperados (máx. 3), aunque la clasificación la hagan las reglas; queda vacía solo si la búsqueda no devolvió nada o falló.
- Q: ¿Cuánto se espera al proveedor de modelos antes de pasar al respaldo? → A: 10 segundos por defecto, configurable por variable de entorno.
- Q: ¿Se excluye el propio `incident_id` de `similar_incident_ids`? → A: Sí, siempre; un incidente nunca es referencia de sí mismo.
- Q: ¿`create_incident` (MCP) expone también `strategy` y `similar_incident_ids`? → A: Sí; la parte de triaje de su respuesta incluye ambos campos, igual que `triage_incident`.
