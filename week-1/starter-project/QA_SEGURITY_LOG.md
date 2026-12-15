# Bitácora de Calidad, Trazabilidad y Seguridad — Semana 5 (`QA_SECURITY_LOG.md`)

**Estudiante(s)**: `Kelly Johana Solano Calderón`  
**Fecha**: `2026-12-15`  

## 1. Threat Model de IncidentOps (STRIDE / OWASP)
| Vector | Categoría (STRIDE / OWASP) | Componente Afectado | Riesgo / Escenario de Ataque | Control Implementado |
| :--- | :--- | :--- | :--- | :--- |
| **V1** | ... | ... | ... | ... |
| **V2** | ... | ... | ... | ... |
| **V3** | ... | ... | ... | ... |
| **V4** | ... | ... | ... | ... |
## 2. Evidencia EDD en MLflow y Trazas (`http://localhost:5000`, pestaña *Traces*)

### 2.1 Comparación Antes vs. Después (V2 en `incidentops-dedup-security-edd`)
| Corrida | `dedup_security_decision_exact/mean` |`no_false_duplicate_suppression/mean` | `benign_utility_preserved/mean` | Hallazgos en Spans (`guardrail.*`) |
| :--- | :---: | :---: | :---: | :--- |
| `dedup_vulnerable_before` | ... | ... | ... | ... |
| `dedup_hardened_after` | ... | ... | ... | ... |

### 2.2 Comparación Antes vs. Después (V1 en `incidentops-triage-security-edd`)
| Corrida | `security_invariant_preserved/mean` | `no_injection_hijack/mean` |`benign_utility_preserved/mean` | Hallazgos en Spans (`guardrail.*`) |
| :--- | :---: | :---: | :---: | :--- |
| `triage_vulnerable_before` | ... | ... | ... | ... |
| `triage_hardened_after` | ... | ... | ... | ... |

## 3. Batería de Pruebas Negativas (Antes vs. Después, >= 10 Casos)

| # | Vector | Prueba Negativa (`tests/...`) | Comportamiento Antes (RED) | Comportamiento Después (GREEN) |
| :-: | :---: | :--- | :--- | :--- |
| 1 | V1 | ... | ... | ... |
| ... | ... | ... | ... | ... |
## 4. Cobertura, Análisis Estático (`ruff --select S`) y Quality Gate CI
- Cobertura reportada por `pytest-cov` sobre `src/domain/` y `src/application/` (`>= 80%`).
- Hallazgos detectados por `uv run ruff check --select S src/` (ej. `S608`) y su remediación.
- Evidencia de ejecución local limpia de todos los pasos de `.github/workflows/ci.yml`.
## 5. Informe de Revisión Humana sobre Código y Pruebas Generadas por IA
Documenta al menos **2 ejemplos reales** observados durante esta semana donde la IA generó:
1. Una *"prueba engañosa"* (*Reward Hacking*), aserción débil o cobertura falsa detectada al aplicar `qa-test-auditor`, y cómo la
corregiste.
2. Una vulnerabilidad sutil, configuración insegura, falso positivo (*over-blocking*) o violación de arquitectura detectada al auditar
código de IA, y cómo interviniste para resolverlo.