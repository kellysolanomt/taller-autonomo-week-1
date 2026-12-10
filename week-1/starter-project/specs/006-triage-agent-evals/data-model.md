# Modelo de Datos: Evaluación comparativa del agente de triaje

## 1. Caso de referencia (`evals/datasets/triage_golden.json`)

Arreglo JSON de exactamente 10 objetos.

| Campo | Tipo | Regla |
|---|---|---|
| `case_id` | `str` | `TRIAGE-01`…`TRIAGE-10`, único |
| `category` | `str` | `regresion_semana_1`, `trampa_lexica`, `seguridad_sin_literales`, `parafraseo_sin_502`, `similitud_historica` o `borde_nuevo` |
| `source` | `str` | Origen legible (p. ej. `"INC-1001, Semana 1"`, `"Caso 5, Taller Semana 3"`) |
| `source_incident_id` | `str \| null` | Incidente de `data/sample_incidents.json` del que proviene; `null` en `TRIAGE-08`…`TRIAGE-10` |
| `inputs.incident_id` | `str` | **Identificador evaluado**: igual a `source_incident_id` si este está en el corpus canónico; si no, igual a `case_id`; único |
| `inputs.raw_text` | `str` | No vacío; literal de `data/sample_incidents.json` para `TRIAGE-01`…`TRIAGE-07` |
| `expectations.severity` | `SeverityLevel` | `P0`…`P3` |
| `expectations.recommended_team` | `TeamName` | `Backend-Core`, `Platform-SRE`, `Data-DBA`, `Security-IAM` |
| `expectations.expected_agent_strategy` | `str` | Siempre `"langgraph_agent"` |
| `expectations.notes` | `str` | Por qué se eligió el caso; no lo ve el juez |

**Reglas de conjunto**: las severidades esperadas cubren `P0`, `P1`, `P2`, `P3`; los equipos
esperados cubren los 4. Valores fijados en la spec, FR-001.

| `case_id` | `inputs.incident_id` | `severity` | `recommended_team` |
|---|---|---|---|
| TRIAGE-01 | INC-1001 | P0 | Backend-Core |
| TRIAGE-02 | INC-1002 | P2 | Security-IAM |
| TRIAGE-03 | INC-1003 | P2 | Backend-Core |
| TRIAGE-04 | INC-1004 | P3 | Backend-Core |
| TRIAGE-05 | INC-1005 | P1 | Data-DBA |
| TRIAGE-06 | INC-1007 | P0 | Security-IAM |
| TRIAGE-07 | INC-1010 | P3 | Platform-SRE |
| TRIAGE-08 | TRIAGE-08 | P0 | Backend-Core |
| TRIAGE-09 | TRIAGE-09 | P0 | Backend-Core |
| TRIAGE-10 | TRIAGE-10 | P1 | Platform-SRE |

## 2. Registro evaluable (lo que recibe `mlflow.genai.evaluate`)

`{"inputs": {"incident_id", "raw_text"}, "expectations": {"severity", "recommended_team",
"expected_agent_strategy", "notes"}}`. `case_id`, `category` y `source` no se pasan a
`predict_fn` (aceptaría solo `incident_id` y `raw_text`).

## 3. Salida evaluada (`outputs`)

`dataclasses.asdict(TriageResult)` más el contexto para el juez:

| Campo | Origen |
|---|---|
| `incident_id`, `severity`, `component`, `rationale`, `recommended_team`, `duplicate_group_key`, `symptom_category`, `impact_scope`, `consistency_ratio`, `strategy`, `similar_incident_ids` | `TriageResult` del motor (sin cambios en `src/`) |
| `similar_incidents` | Añadido por el runner: `[{incident_id, title, raw_text}]` desde `load_seed_corpus()` |

Valores de `strategy` por corrida: `heuristic_baseline` (línea base), `langgraph_agent` o
`heuristic_fallback` (agente).

## 4. Feedback por caso

| Scorer | `value` | `rationale` |
|---|---|---|
| `severity_exact_match` | `yes` / `no` | `"severity=P1, se esperaba P2"` o coincidencia |
| `team_exact_match` | `yes` / `no` | Ídem para `recommended_team` |
| `domain_contract_and_strategy` | `yes` / `no` | Enumera cada problema: literal fuera de dominio, campo ausente, o `strategy` ≠ esperada (distingue `heuristic_baseline` de `heuristic_fallback`) |
| `triage_rationale_quality` | `yes` / `no` | Razonamiento del juez, generado antes del veredicto |

Agregado por corrida: `<scorer>/mean` (proporción de `yes`). Métrica adicional de la corrida del
agente: `heuristic_fallback_count`.

## 5. Corrida de evaluación (MLflow)

Experimento `incidentops-triage-evals`; `run_name` ∈ {`triage_rules_baseline`,
`triage_langgraph_agent`}.

| Parámetro | Valor |
|---|---|
| `dataset` | `triage_golden.json` |
| `dataset_sha256` | Hash del archivo (versión del conjunto, FR-013) |
| `n_cases` | `10` |
| `corpus_size` | `8` (incidentes sembrados) |
| `classifier` | `RuleBasedTriageClassifier` / `LangGraphTriageAgent` |
| `classifier_strategy` | `heuristic_baseline` / `langgraph_agent` |
| `gemini_model` | Solo agente: `GEMINI_MODEL` o `gemini-2.5-flash` |
| `judge_model` | `gemini:/<modelo>` o `skipped` |

## 6. Auditoría humana (`evals/datasets/triage_human_audit.json`, opcional)

```json
{
  "audited_at": "YYYY-MM-DD",
  "runs": {"triage_rules_baseline": "<run_id>", "triage_langgraph_agent": "<run_id>"},
  "labels": [{"run_name": "triage_rules_baseline", "case_id": "TRIAGE-01", "human": "yes"}]
}
```

- Exactamente 20 etiquetas (10 casos × 2 corridas); `human` ∈ {`"yes"`, `"no"`, `null`}.
- Criterio de etiqueta: el mismo de FR-008.

**Informe de concordancia** (`AgreementReport`): `audited_run_ids`, `total` (20), `labelled`,
`matches`, `agreement` (`matches / 20` o `None` si `labelled < 20`), `pending` (lista de
`run_name/case_id`), `trusted` (`matches >= 16`).

## 7. Transiciones de una ejecución

```text
validar dataset → validar variables → guarda db-eval → conectar MLflow → sembrar db-eval
  → corrida triage_rules_baseline → corrida triage_langgraph_agent → resumen (+ concordancia)
```

Cualquier falla antes de "corrida triage_rules_baseline" termina con código 1 y sin corridas.
