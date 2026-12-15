---
name: qa-test-auditor
description: Guiar TDD por contratos (specs/NNN-*.md, puertos de src/application/ports.py) escribiendo primero los casos borde en fase RED, y auditar explícitamente la suite de pruebas generada frente a 4 señales de "prueba engañosa" (reward hacking): aserciones vacías/triviales, mocks que sustituyen la propia lógica bajo prueba, ausencia de casos límite/inválidos, y pruebas que seguirían en verde si se invierte una condición de negocio. Exige cobertura real (no inflada) de src/domain/ y src/application/ medida con pytest-cov. Usar al escribir pruebas nuevas para una spec/contrato, o al auditar una suite ya escrita antes de darla por buena.
---

# Auditor de pruebas QA (TDD guiado por contratos + anti Reward Hacking)

Skill genérica y reutilizable para cualquier feature de IncidentOps con contrato explícito (escenario BDD en `specs/NNN-*.md`, puerto `Protocol` en `src/application/ports.py`, o contrato HTTP/CLI/MCP documentado). Complementa `bdd-acceptance` (cómo mapear escenario→prueba) y `hexagonal-architecture` (qué capa puede importar qué): esta skill se enfoca en si la prueba realmente prueba algo, no solo en su forma o en que esté en verde.

## 1. TDD guiado por contratos — fase RED antes de tocar `src/`

1. Localiza el contrato antes de escribir una sola línea de implementación: el escenario BDD en `specs/NNN-*.md` (Given/When/Then + tabla "Casos borde y criterios de aceptación adicionales"), la firma del puerto en `src/application/ports.py`, o el contrato HTTP/CLI/MCP documentado en `mcp_server.py`/`schemas.py`/docstrings de CLI.
2. Antes de escribir o modificar código en `src/`, escribe en `tests/` **los casos borde y de contrato inválido primero**, no solo el camino feliz: entradas vacías, valores justo en el límite (`max_chars`, `limit=0`, fecha con zona horaria cuando el dominio exige naive), IDs inexistentes, y cualquier fila de la tabla de casos borde de la spec.
3. Ejecuta `uv run pytest -v <archivo_nuevo>` y confirma que cada prueba nueva **falla por la razón correcta**: un `AssertionError` sobre el comportamiento de negocio esperado, nunca un `ImportError`/`AttributeError` por algo que todavía no existe ni un error de sintaxis en la propia prueba. Una prueba RED que falla por el motivo equivocado no sirve de ancla para la fase GREEN.
4. Solo entonces implementa en `src/` lo mínimo necesario para poner esas pruebas en GREEN, y corre la suite completa (`uv run pytest -v`) para confirmar que nada existente se rompió.
5. Si la implementación ya existe cuando llega una prueba nueva (prueba escrita después del código), trátala con más sospecha: audítala explícitamente contra la sección 2 antes de aceptarla, porque pudo haberse ajustado a lo que el código ya hace en vez de al contrato.

## 2. Las 4 señales de "prueba engañosa" (Reward Hacking) — auditar TODA la suite generada

Antes de dar por buena cualquier suite (propia o heredada), revisa cada función `test_*` contra estas 4 señales. Una sola señal presente invalida esa prueba como evidencia de corrección, aunque esté en verde.

**(a) Aserciones vacías o triviales**
- Patrón prohibido: `assert resultado is not None`, `assert response.status_code != 500`, `assert len(lista) >= 0`, o `assert "algo" in texto` sobre un texto tan genérico que casi cualquier salida lo contendría.
- Exigir en su lugar: igualdad exacta sobre el valor de negocio esperado (`assert resultado.severity == "P0"`, `assert response.json() == {...}` cuando el contrato fija la forma completa), nunca solo "no truena" o "devuelve algo".
- Pregunta de auditoría: *¿qué valor de entrada haría que esta aserción fallara?* Si no hay una respuesta clara y concreta, la aserción es trivial.

**(b) Mocks que reemplazan la propia lógica bajo prueba**
- Patrón prohibido: mockear la función o método que el test dice estar probando (p. ej. parchear `IncidentService.triage_incident` para que devuelva un valor fijo y luego aserir sobre ese valor fijo; o un doble de `IncidentRepositoryPort` que reimplementa dentro del test la regla de negocio que debería validar el dominio).
- Un doble de prueba (`FakeStore`, `FakeLLM`, `_StubSemanticSearch`, `_FakeSemanticStore`) es legítimo solo cuando sustituye una **dependencia externa a la capa bajo prueba** (red, LLM, base de datos) para aislarla — nunca cuando sustituye el propio cálculo o decisión que se quiere verificar.
- Pregunta de auditoría: *si borro el cuerpo de la función bajo prueba y la dejo devolviendo un valor fijo, ¿esta prueba lo detecta?* Si la respuesta es no, el mock está haciendo el trabajo que debería hacer la prueba.

**(c) Ausencia de casos límite/inválidos**
- Toda prueba o suite que solo cubre el camino feliz (entrada típica, válida, dentro de rango) es incompleta. Exigir al menos: entrada vacía/`None` donde el contrato la prohíbe, valor justo en el límite y justo fuera del límite (`max_chars`, `min_similarity`, `limit=0` vs `limit=1`), tipo o formato inválido (fecha con zona horaria cuando se exige naive, ID con formato roto), y el caso de "recurso no encontrado" para toda operación que busca por ID.
- Referencia cruzada obligatoria: si la spec tiene tabla "Casos borde y criterios de aceptación adicionales" (ver skill `bdd-acceptance`), cada fila debe tener su prueba; si la spec no tiene esa tabla pero el código sí tiene ramas de validación, señálalo como hallazgo de la spec en vez de inventar el caso borde sin respaldo del contrato.

**(d) Pruebas que seguirían pasando si se invierte una condición de negocio**
- Técnica de auditoría (mutación manual): toma la condición de negocio central que la prueba dice verificar (p. ej. `elapsed_minutes >= 0.75 * allowed_minutes` en `requires_escalation`, o `is_duplicate = bool(duplicates)`) e inviértela mentalmente, o edítala temporalmente en `src/`. Si la prueba sigue en verde, no está probando esa condición — está probando otra cosa, o nada.
- Aplica especialmente a condiciones booleanas y de comparación (`<` vs `<=`, `and` vs `or`, negaciones) en `src/domain/` y `src/application/`: son las que más fácil "pasan" con una aserción floja.
- Si una prueba no sobrevive esta mutación manual, reescríbela con una aserción que distinga explícitamente el caso `True` del caso `False` (dos pruebas, una por cada rama, no una sola con un dato ambiguo que da igual en ambos sentidos).

## 3. Cobertura real (no inflada) de `src/domain/` y `src/application/`

- Medir, no asumir: `uv run pytest --cov=src/domain --cov=src/application --cov-report=term-missing tests/` (el proyecto ya declara `pytest-cov` como dependencia de desarrollo en `pyproject.toml`). Las líneas en `Missing` son ramas sin ninguna prueba, no una aproximación.
- Cobertura de línea alta con pruebas que fallan las señales de la sección 2 es cobertura inflada: una línea "cubierta" por una prueba con aserción trivial (señal a) no es evidencia de corrección, solo de que el intérprete pasó por ahí. Reporta ambas cifras por separado: % de líneas cubiertas, y de esas, % cubierto por una prueba que sobrevive la auditoría de la sección 2.
- Prioriza cobertura de rama (`--cov-branch`) sobre cobertura de línea en `src/domain/triage_rules.py` y `src/domain/sla_calculator.py`: son los módulos con más condicionales de negocio (umbrales P0-P3, 75% de SLA, horario hábil lun-vie 08:00-18:00) y donde una rama sin probar es el escenario más probable de bug real.
- `src/domain/` y `src/application/` son el núcleo que `hexagonal-architecture` protege de depender de frameworks; por eso deben ser 100% probables sin red, sin Docker y sin `GEMINI_API_KEY`. Si una prueba de esas capas necesita red o credenciales para correr, es señal de que algo cruzó la frontera de capa indebidamente — repórtalo, no lo silencies con un `pytest.mark.skip`.
- No infles el número de pruebas para subir el porcentaje: dos pruebas que ejercitan la misma rama con datos casi idénticos no suman cobertura real; prioriza una prueba por rama distinta de la condición de negocio, no una prueba por variación cosmética del dato de entrada.

## Checklist rápido antes de dar por buena una suite

1. ¿Cada prueba nueva se escribió en fase RED (antes del código) y falló por la razón correcta antes de implementar?
2. ¿Ninguna prueba cae en las 4 señales de la sección 2 (aserción trivial, mock de la propia lógica bajo prueba, ausencia de casos borde, sobrevive a invertir la condición de negocio)?
3. ¿Toda fila de "Casos borde y criterios de aceptación adicionales" de la spec correspondiente tiene su prueba?
4. ¿`uv run pytest --cov=src/domain --cov=src/application --cov-report=term-missing` no deja líneas de decisión de negocio en `Missing`?
5. ¿Las pruebas de `src/domain/`/`src/application/` corren sin red, sin Docker y sin `GEMINI_API_KEY`?
