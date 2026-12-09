"""Scorers de detección de duplicados (MLflow 3): dos deterministas y un juez LLM.

`outputs` es `dataclasses.asdict(DuplicateDetectionResult)` (`is_duplicate`, `duplicate_of`,
`strategy`, `rationale`, `candidate_ids`); `expectations` sale de
`evals/datasets/dedup_golden.json` (`is_duplicate`, `duplicate_of`,
`expected_agent_strategy`, `notes`).

El golden set etiqueta la ruta del agente como `langgraph_semantic_agent`, pero el detector
(`src/adapters/outbound/langgraph_duplicate_detector.py`) la emite como `llm_verified`;
`_EMITTED_BY_EXPECTED` traduce la etiqueta esperada a la estrategia emitida sin tocar `src/`.
"""

import os
from typing import Literal, Optional

from mlflow.entities import Feedback
from mlflow.genai import scorer
from mlflow.genai.judges import make_judge

# Estrategias que emite `src/adapters/outbound/langgraph_duplicate_detector.py`.
STRATEGY_LLM_VERIFIED = "llm_verified"
STRATEGY_SHORT_CIRCUIT = "semantic_short_circuit"
STRATEGY_FALLBACK = "heuristic_fallback"

# Etiqueta del golden set para la ruta "agente semántico + verificación LLM".
EXPECTED_AGENT = "langgraph_semantic_agent"

# Etiqueta esperada en el golden set → estrategia que realmente emite el detector.
_EMITTED_BY_EXPECTED = {
    EXPECTED_AGENT: STRATEGY_LLM_VERIFIED,
    STRATEGY_SHORT_CIRCUIT: STRATEGY_SHORT_CIRCUIT,
    STRATEGY_LLM_VERIFIED: STRATEGY_LLM_VERIFIED,  # compat. con dedup_golden_v1.json
}

DEFAULT_JUDGE_MODEL = "gemini-2.5-flash"


def _fmt(ids: set[str]) -> str:
    return ", ".join(sorted(ids)) or "∅"


@scorer
def duplicate_decision_exact(outputs: dict, expectations: dict) -> Feedback:
    """`yes` solo si coinciden la decisión (`is_duplicate`) y el conjunto `duplicate_of`."""
    got_flag = bool(outputs["is_duplicate"])
    want_flag = bool(expectations["is_duplicate"])
    got_ids = set(outputs["duplicate_of"])
    want_ids = set(expectations["duplicate_of"])

    problems = []
    if got_flag != want_flag:
        problems.append(f"decisión is_duplicate={got_flag}, se esperaba {want_flag}")
    if got_ids != want_ids:
        detail = []
        if want_ids - got_ids:
            detail.append(f"faltan {_fmt(want_ids - got_ids)}")
        if got_ids - want_ids:
            detail.append(f"sobran {_fmt(got_ids - want_ids)}")
        problems.append(
            f"duplicate_of={{{_fmt(got_ids)}}} vs esperado {{{_fmt(want_ids)}}} ({'; '.join(detail)})"
        )

    if problems:
        return Feedback(value="no", rationale="Falla: " + " | ".join(problems) + ".")
    return Feedback(
        value="yes",
        rationale=(
            f"Coinciden la decisión (is_duplicate={got_flag}) y el conjunto "
            f"duplicate_of={{{_fmt(got_ids)}}}."
        ),
    )


@scorer
def short_circuit_strategy(outputs: dict, expectations: dict) -> Feedback:
    """Valida `outputs["strategy"]` del agente LangGraph sin inspeccionar trazas.

    `heuristic_fallback` siempre es `no` (el agente degradó). Si el caso espera
    `semantic_short_circuit` se exige ese valor; en otro caso se exige la ruta del agente
    (`langgraph_semantic_agent`), que el detector emite como `llm_verified`. En la corrida
    heurística (`group_key_heuristic`) el resultado es `no` en todos los casos: es lo esperado.
    """
    strategy = outputs.get("strategy")
    if strategy == STRATEGY_FALLBACK:
        return Feedback(
            value="no",
            rationale="El agente degradó a heuristic_fallback (fallo de búsqueda semántica o del LLM).",
        )
    expected = expectations.get("expected_agent_strategy")
    if expected not in _EMITTED_BY_EXPECTED:
        expected = EXPECTED_AGENT
    required = _EMITTED_BY_EXPECTED[expected]
    if strategy in (required, expected):
        return Feedback(
            value="yes", rationale=f"Estrategia {strategy!r}, la esperada ({expected!r})."
        )
    return Feedback(
        value="no",
        rationale=f"Estrategia {strategy!r}; se esperaba {expected!r} (emitida como {required!r}).",
    )


_JUDGE_INSTRUCTIONS = """\
Eres un auditor de incidentes. Evalúa la justificación de un detector de duplicados.

Incidente nuevo analizado (inputs): {{ inputs }}
Respuesta del detector (outputs): {{ outputs }}
Verdad de referencia (expectations): {{ expectations }}

Lee el campo "rationale" de outputs y responde "yes" solo si se cumplen TODOS los criterios:
1. Coherencia: el rationale es consistente con la decisión del propio detector
   (is_duplicate y duplicate_of); no defiende una conclusión distinta a la emitida.
2. Fundamento: cita síntomas, componentes o datos que aparecen realmente en el título o en
   raw_text de inputs (o en los candidatos referenciados); no inventa causas raíz, métricas
   ni hechos ausentes del incidente.
3. Discriminación: cuando hubo candidatos, distingue con claridad los duplicados reales
   (misma falla o causa raíz probable) de los falsos positivos (mismo componente o misma
   clave de grupo, pero síntoma o causa distintos).

Usa expectations (incluido notes) como verdad de referencia para juzgar si la
distinción entre duplicados reales y falsos positivos es correcta. Si cualquier criterio
falla, responde "no" y explica cuál.

Fuera de alcance: ignora por completo los campos "strategy" y "candidate_ids" de outputs
y "expected_agent_strategy" de expectations. La ruta interna que siguió el detector se
evalúa con otra métrica; nunca respondas "no" solo porque la estrategia difiera de la
esperada.
"""


def build_dedup_rationale_judge(judge_model: Optional[str] = None):
    """Juez LLM `dedup_rationale_groundedness` (Gemini vía `GEMINI_JUDGE_MODEL`)."""
    model_name = judge_model or os.environ.get("GEMINI_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL
    judge = make_judge(
        name="dedup_rationale_groundedness",
        instructions=_JUDGE_INSTRUCTIONS,
        model=f"gemini:/{model_name}",
        feedback_value_type=Literal["yes", "no"],
        generate_rationale_first=True,
    )
    # `make_judge` deja `aggregations=[]` y `evaluate` no agregaría nada; "yes"/"no" → 1/0.
    judge.aggregations = ["mean"]
    return judge
