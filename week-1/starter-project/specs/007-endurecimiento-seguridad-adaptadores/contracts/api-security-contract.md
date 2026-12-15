# Contrato de seguridad de la API REST, el contenedor y CI (V4)

Cambios **solo aditivos** sobre `specs/001-triage-endpoint-manual.md`,
`specs/002-active-incidents-summary/` y `specs/004-postgres-container-runtime/`. Ninguna ruta
cambia de forma en el caso exitoso; lo que cambia es el rechazo temprano y el manejo de errores.

## Autenticación — `X-API-Key` / `INCIDENTOPS_API_KEY`

| Variable de entorno | Efecto |
|---|---|
| `INCIDENTOPS_API_KEY` **no configurada** (o vacía) | Comportamiento idéntico a antes de este hito: ningún endpoint exige el header. |
| `INCIDENTOPS_API_KEY` **configurada** | `POST /api/v1/incidents/triage` y `GET /api/v1/incidents/summary` exigen el header `X-API-Key` con el valor exacto. |

Rutas afectadas y respuesta ante credencial ausente/incorrecta:

```http
POST /api/v1/incidents/triage
(sin X-API-Key, o X-API-Key que no coincide)

HTTP/1.1 401 Unauthorized
{"error": "Credencial inválida o ausente."}
```

Un manejador dedicado (`@app.exception_handler(HTTPException)`) reescribe el cuerpo por defecto de
`fastapi.HTTPException` (`{"detail": ...}`) a `{"error": ...}`, unificando la forma con los demás
rechazos de este adaptador (422 de `ValidationError`, 500 genérico). Aplica a cualquier
`HTTPException` que el adaptador levante, no solo a este 401.

`GET /health` **nunca** exige `X-API-Key`, en ninguna configuración:

```http
GET /health
(sin X-API-Key, con INCIDENTOPS_API_KEY configurada)

HTTP/1.1 200 OK
{"status": "ok", "database": "connected"}
```

## Límite de entrada — `raw_text`

```http
POST /api/v1/incidents/triage
{"incident_id": "INC-1", "raw_text": "<más de 4000 caracteres>"}

HTTP/1.1 422 Unprocessable Entity
```

Rechazo a nivel de esquema Pydantic (`TriageRequestSchema`), antes de invocar
`IncidentService.triage_incident` o cualquier repositorio/agente. Un `raw_text` de exactamente
4000 caracteres se acepta.

## Manejo de errores no controlados

```http
(cualquier excepción no controlada durante el manejo de una solicitud)

HTTP/1.1 500 Internal Server Error
{"error": "Error interno inesperado al procesar la solicitud."}
```

El mensaje real de la excepción **no** aparece en el cuerpo de la respuesta; se imprime solo a
`stderr` del proceso del servidor. Este cuerpo fijo es el mismo para cualquier excepción, sin
distinguir tipos (evita que el tipo de excepción filtre detalles de implementación).

## Contenedor — usuario de ejecución

```text
docker run <imagen> whoami
→ appuser   # antes de este hito: root
```

El `Dockerfile` sigue construyendo la imagen con los mismos pasos de `uv sync`/`COPY` (como
`root`, igual que hoy); solo el proceso en ejecución (`CMD`) cambia de usuario.

## CI — análisis estático de seguridad

Paso nuevo e independiente en `.github/workflows/ci.yml`, además del ya existente
(`ruff check src/ evals/ tests/`, fronteras hexagonales) y del de cobertura (`pytest --cov-fail-under=80`):

```yaml
- name: Ruff — análisis estático de seguridad (select S)
  run: uv run ruff check --select S src/
```

Debe terminar con código de salida 0 (sin hallazgos) para que el workflow pase.
