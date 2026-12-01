# ADR-005: Adaptador primario MCP sobre `IncidentService`

- **Estado**: Aceptado
- **Fecha**: 2026-11-30
- **Autor(es)**: Equipo IncidentOps
- **Reemplaza a**: *(ninguno; extiende ADR-003)*

---

## 1. Contexto y Problema

ADR-003 dejó `src/adapters/inbound/` preparado para nuevos adaptadores primarios además de
REST (FastAPI) y CLI (Typer). Se necesita que clientes LLM (protocolo MCP) consuman los casos
de uso de IncidentOps sin duplicar reglas de negocio ni acoplarse a la persistencia. El
transporte `stdio` reserva `stdout` para JSON-RPC, lo que condiciona cómo el adaptador emite
diagnósticos.

---

## 2. Opciones Consideradas

1. **Opción A — Adaptador MCP en `src/adapters/inbound/` que delega en `IncidentService`**:
- *Ventajas*: una sola fuente de verdad (Principio I), paridad con REST/CLI, fronteras
  verificables con Ruff, intercambio de motor vía `DATABASE_URL`.
- *Desventajas*: obliga a añadir casos de uso faltantes (`create_incident`,
  `evaluate_incident_sla`) en la capa de aplicación.
2. **Opción B — Servidor MCP con acceso directo al repositorio/SQL**:
- *Ventajas*: menos código inicial.
- *Desventajas*: duplica reglas de SLA y triaje, rompe la dirección de dependencias y
  acopla el adaptador a `sqlite3`/`psycopg`.

---

## 3. Decisión Arquitectónica

Se adopta la **Opción A**. `src/adapters/inbound/mcp_server.py` usa el SDK oficial
(`mcp.server.MCPServer`), expone cinco herramientas (`triage_incident`, `create_incident`,
`get_active_incidents_summary`, `evaluate_incident_sla`, `check_health`) y obtiene su
servicio de `create_incident_service()` en `src/adapters/outbound/factory.py` (composition
root). Reglas del adaptador: sin importar `sqlite3`, `psycopg`, `pgvector` ni librerías de
agentes; diagnósticos solo a `sys.stderr`; el reloj (`datetime.now()`) y la generación de
identificadores por defecto ocurren únicamente en el adaptador; errores devueltos como
`{"error", "code"}` (400/404/503); docstrings detallados porque el LLM los usa para elegir la
herramienta.

```mermaid
flowchart LR
    LLM[Cliente LLM / MCP] --> MCP[mcp_server.py]
    REST[REST FastAPI] --> SVC
    CLI[CLI Typer] --> SVC
    MCP --> SVC[IncidentService]
    SVC --> DOM[Dominio puro]
    SVC --> PORT[IncidentRepositoryPort]
    FAC[factory.py] -.cablea.-> SVC
    PORT --> SQLITE[SQLite]
    PORT --> PG[PostgreSQL]
```

---

## 4. Consecuencias y Trade-offs

- **Positivas**: nuevo canal de entrada sin tocar el dominio; `create_incident_service()`
  centraliza el cableado; pruebas con repositorio en memoria vía `build_server(service)`.
- **Negativas / Trade-offs**: `create_incident` adelanta parte del alcance de H003; `factory.py`
  ahora importa `IncidentService`; la salida de errores como diccionario difiere del código de
  salida del CLI y de los HTTP status de REST.
