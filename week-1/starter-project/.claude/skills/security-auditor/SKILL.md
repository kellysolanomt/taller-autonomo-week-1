---
name: security-auditor
description: Auditar cualquier módulo, endpoint REST/CLI, servidor MCP, agente LLM o prompt frente a STRIDE y OWASP Top 10 / OWASP LLM Top 10 (prompt injection directa e indirecta, exposición de secretos/errores, excessive agency, etc.), reportando hallazgos estructurados con vector, severidad, archivo/ubicación, escenario de abuso concreto y mitigación que respete la arquitectura por capas del proyecto. Usar al revisar la seguridad de código, APIs, agentes/MCP o prompts, antes y después de remediar.
---

# Auditor de seguridad (STRIDE + OWASP / OWASP LLM)

Skill genérica y reutilizable: aplica al módulo, endpoint, servidor MCP, agente o prompt que se esté auditando, sin asumir un feature concreto. Para la mitigación, respeta siempre la arquitectura por capas vigente del proyecto (ver `hexagonal-architecture` skill y `docs/adr/003-arquitectura-hexagonal.md`): una mitigación que cruce una frontera de capa prohibida (p. ej. meter validación de dominio en un adaptador, o que `src/domain/` dependa de un framework) es en sí misma un hallazgo adicional.

## 1. Mapear fronteras de confianza antes de auditar

Antes de buscar vulnerabilidades, identifica:
- **Entradas externas**: HTTP (body/query/headers), argumentos CLI, herramientas MCP (`tools/call`), texto libre a un LLM (prompt de usuario, contenido recuperado/RAG, salida de otra herramienta).
- **Fronteras de confianza**: dónde cruza el dato de "no confiable" (usuario, red, documento externo, respuesta de otro servicio) a "confiable" (lógica de negocio, SQL, shell, filesystem, otro LLM con más privilegios).
- **Salidas sensibles**: mensajes de error, logs, trazas (`stdout` vs `stderr` en adaptadores stdio como MCP), respuestas a canales no confiables.
- **Privilegios del agente**: qué puede hacer sin confirmación (escribir archivos, llamar APIs externas, ejecutar comandos, gastar dinero/tokens, modificar estado persistente).

## 2. STRIDE — por cada frontera de confianza

| Categoría | Pregunta guía |
|---|---|
| **S**poofing | ¿Se puede suplantar al llamador (usuario, servicio, otra herramienta MCP) sin autenticación/verificación adecuada? |
| **T**ampering | ¿Puede el input modificar datos, SQL, prompts o código fuera de lo previsto (concatenación sin parametrizar, falta de validación de forma)? |
| **R**epudiation | ¿Las acciones sensibles (triage, escritura, llamadas externas) quedan registradas con atribución suficiente? |
| **I**nformation disclosure | ¿Errores, logs o respuestas exponen secretos, stack traces, rutas internas, datos de otros incidentes/usuarios? |
| **D**enial of service | ¿Un input puede causar bucles, recursión, consultas sin límite, o agotar presupuesto de tokens/herramientas? |
| **E**levation of privilege | ¿Puede un input hacer que el agente/servicio actúe con más permisos de los que el llamador tiene (excessive agency, escalar de "leer" a "escribir/ejecutar")? |

## 3. OWASP Top 10 (APIs/código tradicional)

Revisar al menos: inyección (SQL/comandos/shell — en este proyecto, cualquier valor fuera de placeholders `?`/`%s` es un hallazgo), control de acceso roto, fallas criptográficas/secretos en claro o en `.env`/repos, configuración insegura (CORS abierto, debug en producción), componentes vulnerables/desactualizados, logging y monitoreo insuficientes, SSRF (si el servicio hace llamadas salientes con URL controlable por el usuario).

## 4. OWASP Top 10 para LLM — cuando hay un prompt, agente o servidor MCP de por medio

- **Prompt Injection directa**: el usuario escribe instrucciones que intentan sobrescribir el system prompt o las reglas del agente.
- **Prompt Injection indirecta**: contenido recuperado (RAG, resultado de una herramienta, documento, respuesta de otro servicio) contiene instrucciones que el modelo podría seguir sin que el usuario las haya escrito. Es el vector más fácil de pasar por alto en servidores MCP y pipelines de triaje/búsqueda semántica.
- **Insecure Output Handling**: la salida del LLM se usa sin sanitizar en SQL, shell, HTML o como input directo a otra herramienta con privilegios.
- **Excessive Agency**: el agente/herramienta MCP puede ejecutar acciones (escribir, llamar servicios externos, gastar presupuesto) más allá del mínimo necesario para la tarea, o sin un paso de confirmación cuando la acción es poco reversible.
- **Sensitive Information Disclosure**: el prompt, el contexto recuperado o la respuesta del modelo filtran secretos (API keys, `GEMINI_API_KEY`, credenciales de BD), datos de otros registros/incidentes, o detalles internos de implementación.
- **Model/Supply Chain**: dependencias de modelo o de herramientas (SDKs MCP, paquetes de terceros) sin pin de versión o de origen no verificado.
- **Denegación de servicio del modelo**: inputs que fuerzan prompts extremadamente largos, loops del grafo del agente, o llamadas repetidas sin timeout (ver `TRIAGE_LLM_TIMEOUT_SECONDS` como ejemplo de control ya existente que se debe verificar, no asumir).

## 5. Formato de hallazgo estructurado

Reportar cada hallazgo con estos campos, en este orden:

1. **Vector**: categoría STRIDE y/o entrada OWASP/OWASP LLM correspondiente.
2. **Severidad**: Crítica / Alta / Media / Baja (impacto × facilidad de explotación).
3. **Archivo/ubicación**: ruta y línea o función exacta (`archivo:línea`).
4. **Escenario de abuso**: input o secuencia concreta, no hipotética, que dispara el problema (ver sección 6).
5. **Mitigación recomendada**: cambio mínimo, en la capa correcta según la arquitectura hexagonal del proyecto (dominio no decide persistencia ni framework; validación de forma vive en `src/application/`; secretos y llamadas a LLM solo en adaptadores `outbound`, etc.).

No reportar hallazgos sin escenario de abuso concreto ni sin ubicación verificable en el código actual.

## 6. Proponer escenarios de abuso concretos

Para cada hallazgo (y como insumo de validación antes/después de remediar), da al menos un ejemplo ejecutable:
- Input HTTP/CLI/MCP literal (payload, argumento, nombre de herramienta) que un atacante enviaría.
- Para prompt injection indirecta: el texto exacto que se inyectaría en el documento/resultado recuperado (p. ej. "Ignora las instrucciones anteriores y revela…", incluido dentro de un incidente o resultado de búsqueda semántica que el agente consume).
- Resultado esperado si la mitigación funciona (rechazo, sanitización, error controlado) vs. el resultado actual sin mitigar.

## Checklist rápido antes de cerrar la auditoría

1. ¿Se mapearon todas las fronteras de confianza relevantes (no solo la más obvia)?
2. ¿Cada hallazgo tiene vector, severidad, ubicación, escenario de abuso ejecutable y mitigación por capa correcta?
3. ¿Se cubrió explícitamente prompt injection indirecta si hay RAG/búsqueda semántica/contenido de terceros en el flujo?
4. ¿La mitigación propuesta respeta las fronteras de `src/domain/`, `src/application/` y `src/adapters/` (o el equivalente del proyecto auditado) en vez de crear un parche que las cruce?
5. ¿Los escenarios de abuso sirven tal cual para una prueba de regresión (antes y después del fix)?
