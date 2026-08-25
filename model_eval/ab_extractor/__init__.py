"""LLM obligation extraction + SCM rule engine + the two-reader layer.

Re-exported here so `from ab_extractor import ObligationExtractor, scm_verdict`
resolves the package rather than requiring callers to reach into
`ab_extractor.main`.

The two-reader layer is deliberately NOT re-exported from here. `act_graph`
imports langgraph, and a caller that only wants `obligation_is_ab` should not
have to have langgraph installed to get it. Import those directly:

    from ab_extractor.act_graph import build_act_graph
    from ab_extractor.readers import READERS
    from ab_extractor.matching import pair, same
    from ab_extractor.reconcile import reconcile
    from ab_extractor.verdict import act_verdict
    from ab_extractor.versions import engine_version, prompt_sha256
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
    ab_blocked_only_by_inheritance,
    obligation_is_ab,
    obligations_table,
    record_error,
    scm_verdict,
    write_analysis_workbook,
)

__all__ = [
    "ObligationExtractor", "default_caller", "AccountError",
    "scm_verdict", "obligation_is_ab", "record_error",
    "ab_blocked_only_by_inheritance",
    "obligations_table", "combine", "write_analysis_workbook",
    "RESPONSE_SCHEMA", "COST_CATEGORIES", "AB_COST_CATEGORY",
    "DUTY_BEARER_KINDS", "RECIPIENT_KINDS", "ACT_RELATIONS",
]
