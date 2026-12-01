# Guía de validación (quickstart): Agente de triaje

Ejecutar desde `week-1/starter-project`.

## Prerrequisitos

```bash
uv sync
```

No se necesitan `GEMINI_API_KEY`, red ni Docker para las pruebas.

## 1. Suite offline

```bash
uv run pytest -v tests/test_spec_005_triage_agent.py
uv run pytest -v
```

Esperado: todas las pruebas `test_bdd_*` pasan; la suite previa (H001-H004, MCP, Semana 3)
pasa sin modificaciones.

## 2. Fronteras hexagonales

```bash
uv run ruff check src/
```

Esperado: sin violaciones TID251/TID252.

## 3. Respaldo sin credenciales (manual)

```bash
uv run python -m src.adapters.inbound.cli triage --incident-id INC-1 --raw-text "caída total de cobros en checkout"
```

Esperado (sin `GEMINI_API_KEY`): JSON con `"strategy": "heuristic_fallback"` y
`"similar_incident_ids": []`, salida 0.

## 4. Validación de entradas

```bash
uv run python -m src.adapters.inbound.cli triage --incident-id " " --raw-text "x"
```

Esperado: `{"error": ...}` en stderr y salida 1.

## 5. Con agente real (opcional, requiere cuota)

Definir `GEMINI_API_KEY` (y `DATABASE_URL=postgresql://...` con pgvector para recuperar
similares) y repetir el paso 3; esperado `"strategy": "langgraph_agent"`.

Referencias: [contrato](./contracts/triage-contract.md), [modelo de datos](./data-model.md).
