"""Scorers de triaje (MLflow 3): tres deterministas y un juez LLM (spec 006, FR-005).

`outputs` es `dataclasses.asdict(TriageResult)` más `similar_incidents` (contexto que añade
`evals/run_triage_eval.py` para el juez); `expectations` sale de
`evals/datasets/triage_golden.json` (`severity`, `recommended_team`, `expected_agent_strategy`,
`notes`). Los deterministas devuelven `Feedback` `yes`/`no`, que MLflow agrega como 1/0.
"""

import os
from typing import Literal, Optional, get_args

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge

from src.domain.models import SeverityLevel, TeamName

DEFAULT_JUDGE_MODEL = "gemini-2.5-flash"

# Estrategias que emiten los clasificadores de `src/adapters/outbound/langgraph_triage_agent.py`.
EXPECTED_AGENT_STRATEGY = "langgraph_agent"
STRATEGY_BASELINE = "heuristic_baseline"
STRATEGY_FALLBACK = "heuristic_fallback"

# Catálogos del dominio: el dataset y los scorers no pueden desalinearse de `models.py`.
VALID_SEVERITIES: tuple[str, ...] = get_args(SeverityLevel)
VALID_TEAMS: tuple[str, ...] = get_args(TeamName)


def _exact_match(field: str, outputs: dict, expectations: dict) -> Feedback:
    """`yes` solo si `outputs[field]` es igual a `expectations[field]`."""
    if field not in outputs:
        return Feedback(value="no", rationale=f"La respuesta no trae el campo {field!r}.")
    got, want = outputs[field], expectations.get(field)
    if got == want:
        return Feedback(value="yes", rationale=f"{field}={got!r}, el esperado.")
    return Feedback(value="no", rationale=f"{field}={got!r}, se esperaba {want!r}.")


@scorer
def severity_exact_match(outputs: dict, expectations: dict) -> Feedback:
    """Exactitud de severidad: `outputs["severity"] == expectations["severity"]`."""
    return _exact_match("severity", outputs, expectations)


@scorer
def team_exact_match(outputs: dict, expectations: dict) -> Feedback:
    """Exactitud de equipo: `outputs["recommended_team"] == expectations["recommended_team"]`."""
    return _exact_match("recommended_team", outputs, expectations)


def _strategy_problem(strategy: Optional[str], expected: str) -> Optional[str]:
    """Describe por qué `strategy` no es la esperada, o `None` si lo es."""
    if strategy == expected:
        return None
    if strategy == STRATEGY_BASELINE:
        return (
            f"strategy={strategy!r}: respondió la línea base heurística, no el agente "
            f"(se esperaba {expected!r})"
        )
    if strategy == STRATEGY_FALLBACK:
        return (
            f"strategy={strategy!r}: degradación silenciosa del agente al respaldo por reglas "
            f"(se esperaba {expected!r})"
        )
    return f"strategy={strategy!r}, se esperaba {expected!r}"


@scorer
def domain_contract_and_strategy(outputs: dict, expectations: dict) -> Feedback:
    """Contrato de dominio y estrategia (FR-005, FR-006).

    `yes` solo si `severity` está en `P0`…`P3`, `recommended_team` es uno de los 4 equipos
    válidos y `strategy` es la esperada (`langgraph_agent`). La línea base (`heuristic_baseline`)
    y el respaldo (`heuristic_fallback`) puntúan `no` por diseño; la explicación distingue si el
    `no` se debe a un literal fuera de dominio o a la estrategia.
    """
    problems = []
    for field, catalog in (("severity", VALID_SEVERITIES), ("recommended_team", VALID_TEAMS)):
        if field not in outputs:
            problems.append(f"falta el campo {field!r}")
        elif outputs[field] not in catalog:
            problems.append(
                f"literal fuera de dominio: {field}={outputs[field]!r} "
                f"(permitidos: {', '.join(catalog)})"
            )

    expected = expectations.get("expected_agent_strategy") or EXPECTED_AGENT_STRATEGY
    if "strategy" not in outputs:
        problems.append("falta el campo 'strategy'")
    else:
        strategy_problem = _strategy_problem(outputs["strategy"], expected)
        if strategy_problem:
            problems.append(strategy_problem)

    if problems:
        return Feedback(value="no", rationale="Falla: " + " | ".join(problems) + ".")
    return Feedback(
        value="yes",
        rationale=(
            f"severity={outputs['severity']!r} y recommended_team={outputs['recommended_team']!r} "
            f"válidos; strategy={outputs['strategy']!r}, la esperada."
        ),
    )


_JUDGE_INSTRUCTIONS = """\
Eres un auditor de incidentes. Evalúa la justificación ("rationale") de un clasificador de triaje.

Reporte de entrada (inputs): {{ inputs }}
Respuesta del clasificador (outputs): {{ outputs }}

En outputs, "similar_incidents" contiene los incidentes similares que el clasificador recuperó
del historial (identificador, título y texto). Es el único contexto adicional permitido.

Responde "yes" solo si se cumplen TODAS las condiciones:
1. Fundamento: el rationale se apoya exclusivamente en el reporte de entrada (raw_text) y en los
   incidentes de "similar_incidents"; no recurre a conocimiento externo sobre el sistema.
2. Sin alucinaciones: no menciona datos ausentes del reporte y de los similares (métricas,
   cifras, componentes, causas raíz, clientes o tiempos inventados).
3. Coherencia: justifica de forma coherente la "severity" y el "recommended_team" que el propio
   clasificador eligió en outputs, citando el síntoma y el alcance (global, un usuario, staging)
   que aparecen en el reporte. La severidad NO puede atribuirse a palabras de urgencia como
   "urgente", "hoy" o "hoy mismo"; si el rationale lo hace, responde "no".

Juzga solo la calidad de la justificación respecto de la decisión emitida; no evalúes si esa
severidad o ese equipo son los correctos para el incidente (eso se mide con otras métricas).
Ignora los campos "strategy" y "similar_incident_ids" salvo para identificar los similares.
Si cualquier condición falla, responde "no" y explica cuál.
"""


def resolve_judge_model(judge_model: Optional[str] = None) -> str:
    """Nombre del modelo del juez: argumento, si no `GEMINI_JUDGE_MODEL`, si no el por defecto."""
    return judge_model or os.environ.get("GEMINI_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL


def build_triage_rationale_judge(judge_model: Optional[str] = None):
    """Juez LLM `triage_rationale_quality` sobre `gemini:/<modelo>` (FR-008).

    Construirlo no hace llamadas de red: Gemini solo se invoca cuando `evaluate` lo ejecuta.
    """
    judge = make_judge(
        name="triage_rationale_quality",
        instructions=_JUDGE_INSTRUCTIONS,
        model=f"gemini:/{resolve_judge_model(judge_model)}",
        feedback_value_type=Literal["yes", "no"],
        generate_rationale_first=True,
    )
    # `make_judge` deja `aggregations=[]` y `evaluate` no agregaría nada; "yes"/"no" → 1/0.
    judge.aggregations = ["mean"]
    return judge
