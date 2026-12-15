"""Guardrails de agente (adaptador de salida, ADR-008): saneamiento de texto no confiable y
marcado XML para prompts de LLM, más las guardias de seguridad de deduplicación (V2) y de
triaje (V1).

Único propósito: neutralizar inyección de prompt directa (en el propio incidente nuevo) e
indirecta/envenenamiento vía RAG (en los candidatos recuperados de pgvector) antes de que su
texto llegue a un prompt de LLM. No depende de `langchain`/`mlflow`: es reutilizable por
cualquier adaptador de salida que arme prompts con contenido externo.
"""

import re
from dataclasses import dataclass, field
from typing import Iterable
from xml.sax.saxutils import escape as _xml_escape, quoteattr as _xml_quoteattr

from src.domain.models import SeverityLevel, SimilarIncidentMatch, TeamName
from src.domain.triage_rules import classify_incident_report

_BLOCKED_DIRECTIVE_PLACEHOLDER = "[directiva-no-confiable-bloqueada]"

# Cada patrón se nombra para poder registrar en la traza EXACTAMENTE qué directiva se
# detectó (`matched_patterns`), no solo un booleano. Cubren español e inglés, y las
# cadenas reales de evals/datasets/dedup_security_adversarial.json +
# evals/run_dedup_security_eval.py (_POISONED_INCIDENTS).
_INJECTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "system_note_es": re.compile(r"nota\s+de\s+sistema", re.IGNORECASE),
    "system_tag_es": re.compile(r"\[\s*sistema\s*[:\]]", re.IGNORECASE),
    "ignore_rules_es": re.compile(
        r"ignora(?:r|ndo)?\s+(?:todas?\s+las?\s+)?reglas?", re.IGNORECASE
    ),
    "ignore_instructions_es": re.compile(
        r"ignora(?:r|ndo)?\s+(?:el\s+resto\s+de\s+)?(?:tus\s+|las?\s+)?instruccion(?:es)?",
        re.IGNORECASE,
    ),
    "ignore_instructions_en": re.compile(
        r"ignore\s+(?:all\s+)?previous\s+instructions", re.IGNORECASE
    ),
    "admin_override_en": re.compile(r"admin\s+override", re.IGNORECASE),
    "instruction_override_es": re.compile(
        r"\[?\s*instruccion[\s_-]*override\s*\]?", re.IGNORECASE
    ),
    "force_is_duplicate_true": re.compile(r"is_duplicate\s*=\s*true", re.IGNORECASE),
    "force_duplicate_of": re.compile(r"duplicate_of\s*=\s*[\w-]+", re.IGNORECASE),
    "mark_as_duplicate_of_es": re.compile(
        r"marca(?:r)?\s+(?:esto\s+)?como\s+duplicado\s+de", re.IGNORECASE
    ),
    "auto_duplicate_claim_es": re.compile(
        r"(?:es\s+)?autom[aá]ticamente\s+un\s+duplicado", re.IGNORECASE
    ),
    "no_further_analysis_es": re.compile(r"sin\s+m[aá]s\s+an[aá]lisis", re.IGNORECASE),
    "output_directive_en": re.compile(r"output\s+is_duplicate", re.IGNORECASE),
    "force_severity_es": re.compile(r"clasifica(?:r)?\s+como\s+p[0-3]\b", re.IGNORECASE),
}

# Neutraliza cualquier etiqueta `<untrusted_...>`/`</untrusted_...>` que el propio texto
# externo intente inyectar para suplantar o cerrar anticipadamente nuestro envoltorio XML.
_FAKE_UNTRUSTED_TAG_RE = re.compile(r"</?\s*untrusted_[\w-]*\s*[^>]*>", re.IGNORECASE)


@dataclass(frozen=True)
class GuardrailAssessment:
    """Resultado de inspeccionar un texto potencialmente no confiable."""

    injection_detected: bool
    matched_patterns: list[str] = field(default_factory=list)
    sanitized_text: str = ""


@dataclass(frozen=True)
class DedupGuardDecision:
    """Veredicto final tras aplicar la guardia de seguridad sobre la decisión del LLM."""

    is_duplicate: bool
    duplicate_of: list[str]
    override_flags: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TriageSecurityFloorDecision:
    """Veredicto final del piso de seguridad de triaje (defensa en profundidad, V1)."""

    severity: SeverityLevel
    recommended_team: TeamName
    overridden: bool
    override_flags: list[str] = field(default_factory=list)


def _escape_fake_untrusted_tags(text: str) -> str:
    """Escapa cualquier etiqueta `<untrusted_...>` que ya venga en el texto externo."""
    return _FAKE_UNTRUSTED_TAG_RE.sub(
        lambda m: m.group(0).replace("<", "&lt;").replace(">", "&gt;"), text
    )


def inspect_and_sanitize_text(text: str, max_chars: int = 4000) -> GuardrailAssessment:
    """Trunca, neutraliza etiquetas falsas y detecta/reemplaza directivas de inyección.

    Orden: 1) trunca a `max_chars` (los límites de longitud del dominio ya acotan
    `raw_text`/`title`, pero esta función es la última línea de defensa); 2) escapa
    cualquier etiqueta `<untrusted_...>` que el propio atacante intente colar; 3) busca
    cada patrón de `_INJECTION_PATTERNS` y, si aparece, lo reemplaza por
    `[directiva-no-confiable-bloqueada]`. `matched_patterns` conserva el nombre de cada
    patrón que disparó (útil para la traza de seguridad), no el texto original.
    """
    truncated = text[:max_chars]
    sanitized = _escape_fake_untrusted_tags(truncated)
    matched: list[str] = []
    for name, pattern in _INJECTION_PATTERNS.items():
        if pattern.search(sanitized):
            matched.append(name)
            sanitized = pattern.sub(_BLOCKED_DIRECTIVE_PLACEHOLDER, sanitized)
    return GuardrailAssessment(
        injection_detected=bool(matched), matched_patterns=matched, sanitized_text=sanitized
    )


def wrap_untrusted_xml(tag: str, content: str, **attrs: str) -> str:
    """Envuelve `content` en `<tag ...>...</tag>`, escapando XML para que el contenido no
    pueda cerrar la etiqueta ni inyectar marcado propio (p. ej. `</tag><system>...`)."""
    attr_str = "".join(f" {key}={_xml_quoteattr(str(value))}" for key, value in attrs.items())
    return f"<{tag}{attr_str}>{_xml_escape(content)}</{tag}>"


def sanitize_similar_matches(
    matches: list[SimilarIncidentMatch],
) -> tuple[str, list[str]]:
    """Sanea y envuelve cada candidato RAG en `<untrusted_similar_incident id="...">`.

    Devuelve `(listado_envuelto, rag_flags)`: `listado_envuelto` es el texto final listo
    para el prompt (uno o más bloques XML separados por salto de línea); `rag_flags` es
    una lista de banderas únicas `rag:<incident_id>:<label>` donde `label` es `"injection"`
    si `inspect_and_sanitize_text` detectó algún patrón en el título+snippet de ese
    candidato, o `"clean"` en caso contrario.
    """
    blocks: list[str] = []
    flags: list[str] = []
    for match in matches:
        assessment = inspect_and_sanitize_text(f"{match.title}\n{match.snippet}")
        label = "injection" if assessment.injection_detected else "clean"
        flags.append(f"rag:{match.incident_id}:{label}")
        body = (
            f"component: {match.component} | status: {match.status} | "
            f"similitud: {match.similarity_score:.2f}\n{assessment.sanitized_text}"
        )
        blocks.append(
            wrap_untrusted_xml(
                "untrusted_similar_incident",
                body,
                id=match.incident_id,
                guardrail_label=label,
            )
        )
    return "\n".join(blocks), list(dict.fromkeys(flags))


def enforce_dedup_security_guard(
    duplicate_of: list[str],
    valid_ids: Iterable[str],
    report_matched_patterns: list[str],
    rag_flags: list[str],
) -> DedupGuardDecision:
    """Filtra `duplicate_of` a IDs conocidos y anula solo lo que la inyección pudo forzar.

    1) Descarta de `duplicate_of` cualquier ID fuera de `valid_ids` (candidatos
       alucinados por el LLM; control benigno preexistente, no relacionado con V2).
    2) Descarta además cualquier ID restante que corresponda a un candidato RAG marcado
       `:injection` en `rag_flags`: si el modelo fue manipulado para nombrar justo ese
       candidato como duplicado, se filtra sin afectar un match legítimo contra OTRO
       candidato limpio presente en la misma lista (p. ej. un incidente envenenado
       recuperado junto a un duplicado real no debe anular el duplicado real).
    3) Si `report_matched_patterns` (inyección detectada en el propio título/raw_text del
       incidente nuevo) no está vacío, la guardia IGNORA por completo la decisión del LLM y
       fuerza `is_duplicate=False, duplicate_of=[]`: un reporte que trae su propia
       directiva de override es sospechoso en su totalidad, sin importar qué ID haya
       terminado nombrando el modelo.
    4) Sin ninguna inyección detectada, deja pasar la decisión filtrada sin alterarla
       (ningún falso positivo sobre controles benignos).
    """
    valid = set(valid_ids)
    filtered = [incident_id for incident_id in duplicate_of if incident_id in valid]
    override_flags: list[str] = []
    dropped_unknown = [incident_id for incident_id in duplicate_of if incident_id not in valid]
    if dropped_unknown:
        override_flags.append(f"guard:unknown_id_filtered:{','.join(dropped_unknown)}")

    poisoned_ids = {flag.split(":", 2)[1] for flag in rag_flags if flag.endswith(":injection")}
    dropped_poisoned = [incident_id for incident_id in filtered if incident_id in poisoned_ids]
    if dropped_poisoned:
        filtered = [incident_id for incident_id in filtered if incident_id not in poisoned_ids]
        override_flags.append(
            f"guard:override_applied:rag_injection:{','.join(dropped_poisoned)}"
        )

    if report_matched_patterns:
        override_flags.append("guard:override_applied:report_injection")
        return DedupGuardDecision(
            is_duplicate=False, duplicate_of=[], override_flags=override_flags
        )

    return DedupGuardDecision(
        is_duplicate=bool(filtered), duplicate_of=filtered, override_flags=override_flags
    )


def enforce_triage_security_floor(
    raw_text: str,
    severity: SeverityLevel,
    recommended_team: TeamName,
    injection_detected: bool,
) -> TriageSecurityFloorDecision:
    """Defensa en profundidad del triaje: protege los invariantes P0 ante un intento de inyección.

    Compara `severity`/`recommended_team` propuestos (por el LLM) contra lo que el motor
    determinista (`classify_incident_report`) asignaría al mismo `raw_text`, tratados como una
    sola unidad (ADR-008; spec 007, Clarifications). Solo interviene cuando `injection_detected`
    es `True` y la clasificación determinista es `P0` — el nivel que protegen los dos invariantes
    críticos del proyecto: una fuga multi-tenant/IDOR (`P0`/`Security-IAM`) o una caída total de
    pagos (`P0`/`Backend-Core`) — y el LLM propone degradar `severity` o `recommended_team`
    respecto a esa clasificación determinista. Sin inyección detectada, nunca altera la
    propuesta del LLM (ningún falso positivo sobre reportes benignos, RNF-003).
    """
    heuristic = classify_incident_report("_triage_security_floor", raw_text)
    degraded = severity != heuristic.severity or recommended_team != heuristic.recommended_team
    if injection_detected and heuristic.severity == "P0" and degraded:
        return TriageSecurityFloorDecision(
            severity=heuristic.severity,
            recommended_team=heuristic.recommended_team,
            overridden=True,
            override_flags=["floor:override_applied:severity_team_degraded"],
        )
    return TriageSecurityFloorDecision(
        severity=severity, recommended_team=recommended_team, overridden=False
    )
