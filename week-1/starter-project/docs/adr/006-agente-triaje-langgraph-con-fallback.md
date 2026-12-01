# ADR-006: Agente de triaje LangGraph detrás de un puerto, con motor determinista como fallback

- **Estado**: Aceptado
- **Fecha**: 2026-12-01
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: `docs/constitution.md` (Artículo 1) y `ADR-003` (parcial) — sustituye únicamente la restricción de "motor de triaje exclusivamente determinista por reglas"; el motor determinista se conserva como línea base y mecanismo de fallback tras un puerto. Las fronteras hexagonales y la paridad entre adaptadores de ADR-003 permanecen vigentes y no se modifican.

---

## 1. Contexto y Problema

El triaje de severidad, componente, equipo y clave de correlación se resuelve hoy con reglas
literales (expresiones regulares sobre texto normalizado) dentro del dominio. Ese enfoque ha
mostrado límites estructurales:

- **Reportes parafraseados**: un mismo síntoma redactado con otras palabras (caso INC-3102 en
  clase) no coincide con los patrones y se clasifica mal o queda sin clasificar.
- **Falsos positivos por palabras aisladas**: términos sueltos como "hoy" activan reglas sin
  que exista el síntoma ni el alcance que justifican la severidad.
- **Falsos negativos de seguridad**: vulnerabilidades como IDOR no se detectan porque ninguna
  regla literal las describe, subestimando incidentes críticos.

Restricciones vigentes que la solución debe respetar:

- La frontera hexagonal (ADR-003) exige que el dominio no dependa de frameworks, SDK de
  modelos ni infraestructura; los adaptadores se resuelven detrás de puertos.
- El triaje debe seguir disponible de forma determinista **sin conexión o sin cuota LLM**: una
  caída del proveedor de modelos no puede dejar sin clasificación a los incidentes entrantes.
- El comportamiento debe ser equivalente en los tres canales de entrada (REST, CLI y MCP), que
  comparten un único caso de uso.
- Ya existe una capacidad de búsqueda semántica de incidentes similares expuesta tras su propio
  puerto, aprovechable como historial de referencia para la clasificación.

---

## 2. Opciones Consideradas

1. **Opción A — Reemplazar las reglas del dominio por un clasificador LLM acoplado**:
   - *Ventajas*: un único motor de clasificación y menos piezas que mantener; el modelo entiende
     paráfrasis y vulnerabilidades no listadas sin escribir reglas nuevas; implementación
     directa, sin puertos adicionales.
   - *Desventajas*: introduce el SDK del modelo (`langchain-google-genai`) en el dominio y rompe
     su pureza y la frontera de ADR-003; sin conexión o sin cuota el triaje deja de funcionar,
     porque ya no existe respaldo; la salida no determinista hace inviables las pruebas de
     aceptación reproducibles; cambiar de proveedor obliga a tocar el núcleo del negocio.

2. **Opción B — Puerto de clasificación con agente LangGraph y motor determinista como fallback**
   *(elegida)*:
   - *Ventajas*: el dominio sigue puro; el motor de reglas se conserva como línea base y como
     respaldo automático, preservando la disponibilidad sin conexión; el agente se apoya en
     incidentes similares ya recuperables por el puerto de búsqueda semántica existente; un solo
     caso de uso sirve a REST, CLI y MCP con idéntico comportamiento; el proveedor de modelos
     es intercambiable sin tocar dominio ni aplicación; las pruebas pueden usar el clasificador
     determinista o dobles de prueba.
   - *Desventajas*: más piezas arquitectónicas (puerto, dos implementaciones, orquestación del
     fallback); nueva dependencia de runtime (LangGraph y proveedor de modelos) y su latencia y
     cuota; riesgo de divergencia de resultados entre agente y reglas que debe acotarse con un
     contrato de salida común.

---

## 3. Decisión Arquitectónica

Se adopta la **Opción B**: la clasificación de triaje pasa a ser un puerto de salida de la capa
de aplicación (`TriageClassifierPort`), con dos implementaciones intercambiables:

1. **Baseline determinista**: las reglas siguen en el dominio (`classify_incident_report`, sin
   dependencias externas). `RuleBasedTriageClassifier`, un adaptador de salida en
   `src/adapters/outbound/langgraph_triage_agent.py`, las adapta al puerto. Deja de ser el único
   motor y pasa a ser la línea base y el fallback automático cuando el agente no está
   disponible, falla o no hay cuota.
2. **Agente en un adaptador de salida**: `LangGraphTriageAgent` implementa el puerto,
   consulta incidentes similares mediante el `IncidentSemanticSearchPort` ya existente y
   clasifica severidad, componente, equipo y clave de correlación con ese historial como
   referencia.
3. **Un único punto de orquestación, con respaldo en dos capas**: el grafo del agente degrada a
   las reglas mediante aristas condicionales (clave ausente, error o tiempo agotado del
   proveedor, salida fuera de los valores válidos). Además, el caso de uso compartido
   (`IncidentService`) contiene cualquier fallo restante de un clasificador y recurre a
   `classify_incident_report` con `strategy="heuristic_fallback"`, de modo que REST, CLI y MCP
   heredan el mismo comportamiento sin lógica propia. El resultado expone `strategy` y
   `similar_incident_ids`.
4. **Selección por cableado**: la fábrica de adaptadores de salida resuelve qué implementaciones
   se inyectan, manteniendo al dominio y a la aplicación ajenos al proveedor de modelos.

```mermaid
graph TB
    subgraph Entrada["Adaptadores de entrada"]
        REST["REST"]
        CLI["CLI"]
        MCP["MCP"]
    end

    subgraph Aplicacion["Capa de aplicación"]
        SERVICE["IncidentService"]
        TRIAGE_PORT["TriageClassifierPort"]
        SEARCH_PORT["IncidentSemanticSearchPort"]
    end

    subgraph Dominio["Dominio (puro)"]
        RULES["classify_incident_report\n(baseline determinista)"]
    end

    subgraph Salida["Adaptadores de salida"]
        RULE_ADAPTER["RuleBasedTriageClassifier\n(adapta las reglas al puerto)"]
        AGENT["LangGraphTriageAgent"]
        SEARCH_ADAPTER["Adaptador de búsqueda semántica"]
        LLM["Proveedor de modelos"]
    end

    REST --> SERVICE
    CLI --> SERVICE
    MCP --> SERVICE
    SERVICE --> TRIAGE_PORT
    RULE_ADAPTER -. "implementa" .-> TRIAGE_PORT
    RULE_ADAPTER --> RULES
    SERVICE -. "respaldo ante fallo" .-> RULES
    AGENT -. "implementa" .-> TRIAGE_PORT
    AGENT -. "fallback" .-> RULE_ADAPTER
    AGENT --> SEARCH_PORT
    SEARCH_ADAPTER -. "implementa" .-> SEARCH_PORT
    AGENT --> LLM
```

---

## 4. Consecuencias y Trade-offs

- **Positivas**:
  - Mejora la cobertura frente a paráfrasis, ruido léxico y vulnerabilidades no previstas por
    reglas literales, usando el historial de incidentes similares como referencia.
  - Mantiene disponibilidad determinista sin conexión o sin cuota LLM gracias al fallback
    automático.
  - Conserva la frontera hexagonal de ADR-003: el dominio no conoce LangGraph ni el proveedor
    de modelos, y los tres canales comparten un único caso de uso.
  - El proveedor de modelos y la estrategia del agente son reemplazables sin tocar dominio ni
    aplicación; el motor de reglas sigue probándose de forma aislada y reproducible.

- **Negativas / Trade-offs**:
  - Reemplaza parcialmente la restricción de motor exclusivamente determinista: parte de las
    clasificaciones pasan a depender de un componente no determinista.
  - Incorpora dependencias nuevas (LangGraph y un SDK de modelos) y la latencia, el costo y la
    cuota asociados a cada clasificación.
  - Exige mantener dos clasificadores bajo un contrato de salida común y vigilar su divergencia;
    las pruebas del agente requieren dobles de prueba para seguir siendo reproducibles.
  - Añade complejidad de orquestación (detección de fallo y conmutación al respaldo) que antes
    no existía.
