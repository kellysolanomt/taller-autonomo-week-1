# ADR-007: Plataforma de evaluación de agentes LangGraph con MLflow 3 autohospedado bajo un perfil `eval` aislado

- **Estado**: Aceptado
- **Fecha**: 2026-12-09
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: *(ninguno)*

---

## 1. Contexto y Problema

Desde ADR-006 el triaje y la detección de incidentes similares dependen de agentes LangGraph
respaldados por un LLM (Gemini). A diferencia del motor determinista por reglas, su
comportamiento no puede verificarse únicamente con aserciones exactas: un cambio de prompt,
de modelo o de umbral de similitud puede degradar la calidad sin que ninguna prueba de
aceptación falle. El proyecto necesita, por tanto, una **plataforma de evaluación
sistemática** que permita ejecutar conjuntos de datos de referencia, combinar métricas
deterministas con jueces LLM, comparar ejecuciones entre sí y conservar su historial.

La decisión estructural es **qué plataforma de evaluación y seguimiento de experimentos se
adopta y dónde se ubica respecto a la arquitectura y al runtime existentes**. Es difícil de
revertir porque fija el SDK con el que se escriben los evaluadores, el formato en que se
persisten ejecuciones y métricas, y la topología de contenedores del entorno de desarrollo.

Restricciones vigentes que la solución debe respetar:

- **Ejecución local y coherente con el runtime de contenedores** definido en ADR-004: la
  plataforma debe poder levantarse junto a los servicios existentes, sin infraestructura de
  orquestación adicional (p. ej. Kubernetes).
- **Fronteras hexagonales intactas** (ADR-003): el dominio y la capa de aplicación no pueden
  depender de librerías de evaluación ni de trazado; la evaluación es un consumidor externo
  del núcleo, nunca al revés.
- **Aislamiento de los datos operativos**: sembrar corpus de referencia o ejecutar
  evaluaciones no puede insertar, modificar ni borrar registros en la base operativa.
- **Sin licencias pagas ni cuentas externas**: cualquier integrante del curso debe poder
  reproducir las evaluaciones sin registrarse en un SaaS ni enviar datos de incidentes a un
  tercero distinto del proveedor LLM ya adoptado en ADR-006.
- **Jueces LLM sobre el mismo proveedor** que usan los agentes (Gemini), para no introducir
  una segunda credencial ni un segundo proveedor.

---

## 2. Opciones Consideradas

1. **Opción A — MLflow 3 autohospedado**: imagen oficial de MLflow 3 en un único contenedor,
   con almacén de metadatos SQLite y artefactos sobre un volumen local, activado solo bajo un
   perfil de Compose dedicado a evaluación junto a una base PostgreSQL de evaluación propia.
- *Ventajas*: licencia Apache 2.0 sin restricciones de uso; un solo contenedor liviano sin
  servicios auxiliares; SDK unificado para GenAI (`mlflow.genai.evaluate()`, evaluadores
  personalizados con `@scorer` y jueces con `make_judge`) que admite modelos `gemini:/` como
  juez; mismo servidor sirve UI, seguimiento de ejecuciones y artefactos; se alinea con la
  convención de Compose ya vigente (servicios con *healthcheck* y volúmenes nombrados).
- *Desventajas*: la visualización de trazas de grafos LangGraph es menos especializada que la
  del ecosistema LangChain; el almacén SQLite no está pensado para muchos escritores
  concurrentes; añade una dependencia pesada (MLflow) al entorno de evaluación.

2. **Opción B — LangSmith** (junto a `openevals` / `agentevals`):
- *Ventajas*: es el estándar nativo del ecosistema LangChain/LangGraph; trazado de nodos del
  grafo de primera clase; evaluadores prediseñados para trayectorias de agentes y
  comparación de experimentos muy pulida.
- *Desventajas*: el plan gratuito solo existe en la nube, lo que exige una cuenta externa y
  enviar prompts y textos de incidentes a un tercero adicional; el autohospedaje está
  restringido al plan Enterprise de pago y se despliega sobre Kubernetes, incompatible con el
  runtime Compose de ADR-004.

3. **Opción C — Arize Phoenix autohospedado**:
- *Ventajas*: un solo contenedor liviano; instrumentación basada en OpenTelemetry, estándar
  abierto y portable; buena UI de trazas y de evaluaciones con jueces LLM.
- *Desventajas*: se distribuye bajo Elastic License 2.0 (no es una licencia OSI y restringe
  ciertos usos como servicio gestionado); el ecosistema Python está dividido en múltiples
  paquetes (cliente, evaluaciones, instrumentadores OTel por framework) que deben
  versionarse de forma coordinada.

4. **Opción D — Langfuse autohospedado**:
- *Ventajas*: núcleo de código abierto bajo licencia MIT; UI muy completa para trazas,
  conjuntos de datos, anotación humana y gestión de prompts; integración directa con
  LangChain/LangGraph.
- *Desventajas*: su despliegue autohospedado actual requiere 6–7 contenedores (aplicación web,
  *worker*, PostgreSQL, ClickHouse, Redis, MinIO), con un consumo de RAM elevado para
  equipos de desarrollo locales y una superficie operativa desproporcionada frente al resto
  del runtime del proyecto.

---

## 3. Decisión Arquitectónica

Se adopta la **Opción A — MLflow 3 autohospedado**, activado exclusivamente bajo el perfil
`eval` de Compose junto a una base de datos de evaluación dedicada (`db-eval`), separada de la
base operativa (`db`).

Justificación frente a las restricciones:

- **Local y coherente con Compose**: es la única opción que cumple con un solo contenedor sin
  licencia restrictiva y sin Kubernetes; el perfil `eval` hace que ni `mlflow` ni `db-eval`
  arranquen en el runtime por defecto, por lo que el entorno operativo de ADR-004 no cambia.
- **Fronteras hexagonales**: el arnés de evaluación vive en un directorio `evals/` fuera de
  `src/`. Actúa como un adaptador primario más: consume el núcleo únicamente a través de la
  capa de aplicación y de la fábrica de adaptadores de salida, igual que REST, CLI o MCP. Ni
  el dominio ni la aplicación conocen MLflow; la dependencia apunta siempre de `evals/` hacia
  `src/`.
- **Aislamiento de datos**: el corpus de referencia se siembra en `db-eval`, con volumen
  propio; la base operativa nunca es destino del arnés.
- **Sin cuentas ni licencias pagas**: Apache 2.0 y almacenamiento local; el único servicio
  externo es la API de Gemini ya adoptada en ADR-006, reutilizada como juez.
- Se descarta LangSmith por exigir nube o plan Enterprise; Phoenix por su licencia no OSI y
  su ecosistema fragmentado; Langfuse por el coste operativo de su topología multicontenedor
  en entornos locales.

```mermaid
flowchart LR
    subgraph perfil_default["Perfil por defecto (runtime operativo)"]
        api["api"]
        db[("db<br/>PostgreSQL operativa")]
    end

    subgraph src["src/ (hexagonal)"]
        inbound["adapters/inbound<br/>REST · CLI · MCP"]
        application["application<br/>servicios y puertos"]
        domain["domain<br/>núcleo puro"]
        outbound["adapters/outbound<br/>repositorios · agentes · factory"]
    end

    subgraph evals_dir["evals/ (fuera de src/)"]
        harness["arnés de evaluación<br/>datasets · scorers · runners"]
    end

    subgraph perfil_eval["Perfil eval (Compose)"]
        dbeval[("db-eval<br/>PostgreSQL de evaluación")]
        mlflow["mlflow<br/>MLflow 3 · SQLite + artefactos"]
    end

    gemini["Gemini API<br/>(proveedor LLM externo)"]

    api --> inbound
    inbound --> application
    application --> domain
    outbound -. implementa puertos .-> application
    outbound --> db
    outbound --> gemini

    harness --> application
    harness --> outbound
    harness --> dbeval
    harness --> mlflow
    mlflow --> gemini
```

---

## 4. Consecuencias y Trade-offs

- **Positivas**:
  - El dominio y la capa de aplicación siguen libres de dependencias de evaluación y
    trazado; las reglas de frontera de ADR-003 no requieren excepciones.
  - La base operativa queda protegida por construcción: el arnés solo conoce `db-eval`.
  - El entorno de evaluación es reproducible por cualquier integrante sin cuentas ni costes
    de licencia, y no altera el runtime por defecto.
  - Evaluadores deterministas y jueces LLM conviven bajo un mismo SDK, con historial de
    ejecuciones comparable en una sola UI.
  - La imagen fijada por versión y el almacenamiento en volúmenes nombrados permiten
    reconstruir o descartar el entorno de evaluación sin efectos sobre el resto del sistema.
- **Negativas / Trade-offs**:
  - Los jueces LLM dependen de la API de Gemini: introducen coste por cuota, latencia y
    resultados no deterministas que deben interpretarse con márgenes, no como aserciones.
  - El almacén SQLite de MLflow no es adecuado para un equipo que registre ejecuciones de
    forma concurrente; escalar a ese escenario exigirá migrar el almacén a PostgreSQL.
  - La inspección de trazas de LangGraph es menos rica que en LangSmith; si el depurado de
    trayectorias de agentes pasa a ser crítico, habrá que reconsiderar esta decisión en un
    ADR nuevo.
  - Se asume mantener dos servicios y dos volúmenes adicionales, y actualizar
    deliberadamente la versión fijada de la imagen de MLflow.
