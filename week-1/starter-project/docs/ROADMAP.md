# Roadmap — IncidentOps

Hoja de ruta de producto y operaciones. Los hitos se presentan en orden de evolución; el alcance de cada uno puede ajustarse según lo que se aclare en su momento.

## H001 — Triaje multi-interfaz

- **Objetivo:** Exponer la clasificación y el enrutamiento determinista de reportes como servicio HTTP y comando CLI, sin persistencia, para consumo inmediato desde web y terminal.
- **Resultados esperados:** Un reporte entrante obtiene la misma clasificación y destino sin importar la interfaz; `POST /api/v1/incidents/triage` y el comando `triage --incident-id ... --raw-text ...` comparten el mismo caso de uso; el resultado está disponible al instante y no deja estado almacenado.
- **Especificación:** `specs/001-triage-endpoint-manual.md`.
- **Fuera de alcance:** Guardar los reportes o sus resultados, historial de clasificaciones, edición manual de reglas, autenticación, procesamiento por lote y adaptador MCP.

## H002 — Resumen de incidentes activos

- **Objetivo:** Permitir consultar los incidentes actualmente activos, los incumplimientos de SLA y el filtrado por componente desde web y terminal.
- **Resultados esperados:** Una vista consolidada de incidentes activos, con incumplimientos de SLA visibles y filtrado por componente, consistente entre interfaces.
- **Fuera de alcance:** Crear o modificar incidentes desde el resumen, notificaciones automáticas, exportación de reportes y contratos o rutas de interfaz aún no definidos.

## H003 — Ciclo de vida, duplicados y SLA

- **Objetivo:** Registrar incidentes entrantes de forma persistente, alertar cuando ya exista otro equivalente abierto y auditar su SLA en cualquier instante de referencia, con el mismo comportamiento disponible desde la API HTTP y desde la herramienta CLI.
- **Resultados esperados:** Los incidentes quedan registrados y consultables en el tiempo; los duplicados abiertos se señalan al ingresar uno nuevo; el estado de SLA puede evaluarse para cualquier instante de referencia; estas tres capacidades se comportan de forma idéntica tanto por la API HTTP como desde el CLI.
- **Fuera de alcance:** Fusión automática de duplicados, escalamiento o reasignación automática, edición del historial de incidentes y políticas de retención o archivado.

## H004 — Persistencia relacional dedicada y runtime en contenedores

- **Objetivo:** Preparar el servicio para una ejecución reproducible en contenedores, con una base de datos relacional dedicada y un chequeo real de conectividad operativa.
- **Resultados esperados:** El servicio arranca de forma reproducible en contenedores, opera contra su base de datos dedicada y reporta de forma fiable si la conectividad con ella es operativa.
- **Fuera de alcance:** Alta disponibilidad, replicación o respaldo automatizado, orquestación multi-entorno, monitoreo avanzado y contratos o rutas de interfaz aún no definidos.

## H005 — Triaje agéntico con respaldo determinista

- **Objetivo:** Sustituir las reglas literales de clasificación de severidad, componente, equipo y clave de correlación por un agente inteligente que utilice el historial de incidentes similares como referencia, conservando el motor determinista como respaldo automático.
- **Resultados esperados:** La clasificación se apoya en incidentes similares previos; si el agente no está disponible o falla, el motor determinista responde automáticamente; el comportamiento es equivalente en REST, CLI y MCP.
- **Fuera de alcance:** Aprendizaje o reentrenamiento automático, edición manual de la clasificación, escalamiento o reasignación automática y contratos o rutas de interfaz aún no definidos.

## H006 — Evaluación Sistemática de Agentes (Graders & Evals)

- **Objetivo:** Disponer de una suite reproducible que compare cuantitativamente los clasificadores deterministas heredados frente a los agentes LangGraph en métricas exactas y calidad de justificación (LLM-as-a-Judge) sobre una plataforma de evaluación autohospedada en contenedores.
- **Resultados esperados:** Un corpus canónico y un conjunto de casos de referencia versionados se evalúan de forma repetible contra una base de evaluación aislada de la operativa; cada corrida registra, por caso y en agregado, métricas exactas de decisión y estrategia junto con la calificación del juez sobre la justificación; el baseline determinista y el agente quedan comparados lado a lado en un reporte exportable; las pruebas de la suite se ejecutan sin red ni servicios externos.
- **Fuera de alcance:** Evaluación continua en producción o sobre tráfico real, ajuste o reentrenamiento automático de modelos a partir de los resultados, umbrales de calidad que bloqueen despliegues, paneles de monitoreo permanentes y contratos o rutas de interfaz aún no definidos.

## H007 — Endurecimiento de Seguridad en Adaptadores y Quality Gates

- **Objetivo:** Cerrar los vectores de seguridad V1 (inyección de prompt directa e Indirect RAG Poisoning en `LangGraphTriageAgent`, STRIDE Spoofing & Tampering / OWASP LLM01) y V4 (seguridad OWASP en la API HTTP, el contenedor y el análisis estático: falta de autenticación opcional, límites de entrada, manejo seguro de excepciones, usuario `root` en el `Dockerfile` y ausencia de `ruff --select S` en CI), consolidando esa defensa junto a la ya remediada de V2 (envenenamiento indirecto/inyección directa en la deduplicación semántica) y V3 (confused deputy / excessive agency en el adaptador MCP), siempre en los adaptadores y sin que ninguna mitigación cruce hacia `src/domain/` ni `src/application/`.
- **Resultados esperados:** `src/adapters/outbound/langgraph_triage_agent.py` sanea y delimita (etiquetas XML) `raw_text` y los incidentes similares recuperados de pgvector antes de interpolarlos en el prompt, con la misma disciplina que `agent_guardrails.py` ya aplica en la deduplicación; `src/adapters/inbound/api/` admite `X-API-Key` opcional, valida longitud máxima de entrada y no filtra detalles internos en sus respuestas de error; el `Dockerfile` ejecuta el proceso con un usuario sin privilegios; el pipeline de CI corre `ruff --select S` sobre `src/` como quality gate adicional a `ruff check`/`pytest`. El dominio y la aplicación permanecen sin cambios y sin conocer la existencia de estos controles.
- **Fuera de alcance:** Autenticación de usuarios finales (OAuth/sesiones), rotación o custodia de secretos en un vault externo, WAF o rate limiting de red, y reentrenamiento o ajuste del modelo del agente.
