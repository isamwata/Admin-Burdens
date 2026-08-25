"""Version identifiers the burden register stores on every run.

`extraction_run.prompt_sha256`, `extraction_run.engine_version` and
`act_text.cleaner_version` are all NOT NULL in the register, and they exist for
one reason: results are not comparable across a change in any of them. Storing
them is what lets a later query separate two populations instead of averaging
over them.

All three are derived from source rather than hand maintained. A version number
somebody has to remember to bump is a version number that silently goes stale,
and the failure mode is invisible: rows keep claiming a version that no longer
describes the code that wrote them. Hashing the source costs a rebuild of work
that was free anyway when a comment changes, which is the safe direction to be
wrong in.
"""

from __future__ import annotations

import hashlib
import inspect


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _short(text: str, n: int = 12) -> str:
    return _sha256(text)[:n]


def prompt_sha256() -> str:
    """The full 64 character digest of the prompt, as the register's column
    width expects.

    Covers the system instructions AND the user template. Both are sent on every
    call and a change to either changes what the model sees, so hashing only the
    system prompt would call two incomparable runs comparable.
    """
    from .main import SYSTEM_PROMPT, USER_TEMPLATE
    return _sha256(SYSTEM_PROMPT + "\n" + USER_TEMPLATE)


def engine_version() -> str:
    """Identity of the deterministic layer, which is what decides the verdict.

    The register stores `counts_as_ab`, `ab_scope` and `rule_reason` on every
    obligation rather than recomputing them on read, precisely so a later rule
    change cannot silently rewrite past verdicts. That only works if the rows
    record which version of the rules produced them.

    Covers the SCM engine, the matching, the reconciliation and the verdict,
    because all four contribute to those stored columns.
    """
    from . import matching, reconcile, verdict
    from . import main
    sources = [inspect.getsource(m) for m in (matching, reconcile, verdict)]
    # Only the rule engine's own functions from main, not the whole module: the
    # prompt lives there too and is versioned separately.
    for fn in (main.obligation_is_ab, main.ab_blocked_only_by_inheritance):
        sources.append(inspect.getsource(fn))
    return "ab_extractor/rules@" + _short("\n".join(sources))


def cleaner_version() -> str:
    """Identity of the text cleaner.

    `llm_text` is what the model was actually sent, and the cleaner decides it:
    the zone split, the structure injection, the language routing. Two acts
    cleaned by different versions were not given the same document, so the
    reading is not comparable even when the prompt is identical.
    """
    try:
        from staatsblad_cleaning import main as cleaner
    except ImportError:
        return "staatsblad_cleaning@unavailable"
    return "staatsblad_cleaning@" + _short(inspect.getsource(cleaner))
