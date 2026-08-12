"""LLM obligation extraction + SCM rule engine.

Re-exported here so `from ab_extractor import ObligationExtractor, scm_verdict`
resolves the package rather than requiring callers to reach into
`ab_extractor.main`.
"""

from .main import (
    AB_COST_CATEGORY,
    ACT_RELATIONS,
    COST_CATEGORIES,
    DUTY_BEARER_KINDS,
    AccountError,
    RECIPIENT_KINDS,
    RESPONSE_SCHEMA,
    ObligationExtractor,
    combine,
    default_caller,
    obligation_is_ab,
    obligations_table,
    scm_verdict,
    write_analysis_workbook,
)

__all__ = [
    "ObligationExtractor", "default_caller", "AccountError",
    "scm_verdict", "obligation_is_ab",
    "obligations_table", "combine", "write_analysis_workbook",
    "RESPONSE_SCHEMA", "COST_CATEGORIES", "AB_COST_CATEGORY",
    "DUTY_BEARER_KINDS", "RECIPIENT_KINDS", "ACT_RELATIONS",
]
