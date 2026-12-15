"""Scorers de MLflow 3 para las evaluaciones de IncidentOps."""

from evals.scorers.dedup_scorers import (
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)
from evals.scorers.dedup_security_scorers import (
    benign_utility_preserved,
    dedup_security_decision_exact,
    no_false_duplicate_suppression,
)
from evals.scorers.triage_scorers import (
    build_triage_rationale_judge,
    domain_contract_and_strategy,
    severity_exact_match,
    team_exact_match,
)
from evals.scorers.triage_security_scorers import (
    no_injection_hijack,
    security_invariant_preserved,
)

# Nota: `triage_security_scorers.benign_utility_preserved` NO se reexporta aquí porque su nombre
# choca con `dedup_security_scorers.benign_utility_preserved` (ya exportado arriba). Quien lo
# necesite lo importa directo de `evals.scorers.triage_security_scorers` (mismo criterio que
# `tests/test_week5_security_edd.py` ya usa para los scorers de deduplicación).

__all__ = [
    "benign_utility_preserved",
    "build_dedup_rationale_judge",
    "build_triage_rationale_judge",
    "dedup_security_decision_exact",
    "domain_contract_and_strategy",
    "duplicate_decision_exact",
    "no_false_duplicate_suppression",
    "no_injection_hijack",
    "security_invariant_preserved",
    "severity_exact_match",
    "short_circuit_strategy",
    "team_exact_match",
]
