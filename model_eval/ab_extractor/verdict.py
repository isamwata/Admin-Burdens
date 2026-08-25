"""The act-level verdict, and the near misses that would otherwise vanish.

No model, and free to re-run. Everything here is a pure function of the ledger.

Two probes exist because the pipeline was losing real obligations without trace.
Both leave every verdict exactly as it was; they only stop the loss being
silent, so a reviewer can see the population a false negative hides in.
"""

from __future__ import annotations

from typing import Sequence

from .main import (AB_BEARERS_WIDE, ab_blocked_only_by_inheritance,
                   obligation_is_ab)
from .matching import ATTRIBUTION_FIELD, pair


def ab_blocked_only_by_semi_public(ob: dict, act_relation: str,
                                   bearers: set = AB_BEARERS_WIDE) -> bool:
    """True when a semi_public bearer is the ONLY thing keeping this out.

    `obligation_is_ab` writes "needs review" into its reason string for these
    and then returns False, and nothing downstream reads that string. So they
    disappear exactly the way inherited obligations did before the inheritance
    probe existed.

    SCM definition A turns on whether the body covers its own costs, which the
    act text rarely states. Guessing would be worse than surfacing it.
    """
    if ob.get("duty_bearer_kind") != "semi_public":
        return False
    if obligation_is_ab(ob, act_relation, bearers)[0]:
        return False
    probe = dict(ob)
    probe["duty_bearer_kind"] = "private_business"
    return obligation_is_ab(probe, act_relation, bearers)[0]


PROBES = (
    (ab_blocked_only_by_inheritance, f"excluded only by {ATTRIBUTION_FIELD}"),
    (ab_blocked_only_by_semi_public, "excluded only by semi_public bearer"),
)


def _probe_both(records: dict[str, dict], test,
                order: Sequence[str] | None = None) -> list[dict]:
    """Run one near-miss probe over both readers and dedupe by pairing.

    Without the dedupe an obligation both readers flagged appears twice in the
    review queue, which makes the queue look worse than it is and double counts
    the near miss.
    """
    names = list(order) if order else list(records)
    hits = {n: [o for o in (records[n].get("obligations") or [])
                if test(o, records[n].get("act_relation"))] for n in names}
    a_name, b_name = names
    pairs, a_only, b_only = pair(hits[a_name], hits[b_name])
    return ([{**a, "found_by": "both"} for a, _ in pairs]
            + [{**o, "found_by": f"{a_name} only"} for o in a_only]
            + [{**o, "found_by": f"{b_name} only"} for o in b_only])


def act_verdict(records: dict[str, dict], reconciled: dict,
                order: Sequence[str] | None = None) -> dict:
    """One act's verdict, plus the review rows the probes add.

    `ab` is True only when both readers agreed on at least one burden. One
    agreed obligation is enough. None at all is a real answer of no, not an
    absence of one.

    `ab` is None only when a reader failed. An act where both readers crashed
    and an act with genuinely no obligations both produce an empty list, and in
    a measurement pipeline conflating them biases the burden rate downward: the
    first is missing data, the second is a finding.
    """
    names = list(order) if order else list(records)
    accepted = reconciled.get("accepted") or []
    review = list(reconciled.get("review") or [])
    act_conflict = reconciled.get("act_conflict")

    near_miss = {}
    for test, label in PROBES:
        hits = _probe_both(records, test, names)
        near_miss[label] = len(hits)
        review += [{**o, "why_review": label} for o in hits]

    failed = [n for n in names
              if not records[n] or records[n].get("error") is not None]

    # Two independent questions, which is why the register stores them as two
    # columns rather than one label.
    #
    # `ab`: did BOTH readers identify at least one administrative burden? One
    # agreed obligation is enough for yes, and none means no. A single reader's
    # claim is not agreement; that is what the review queue exists for.
    # None means the question has no answer because a reader failed, which is
    # missing data rather than a finding of no.
    #
    # `needs_review`: is there anything here a person should look at? This is
    # orthogonal. An act can be a burden and still need review, and an act can
    # be no burden and still need review.
    #
    # They were previously collapsed into one four-state label in which
    # needs_review displaced no. That made every queued act look like an
    # unanswered AB question when the answer was already no, and it understated
    # the count of acts that create no burden.
    ab = None if failed else bool(accepted)
    needs_review = bool(failed or review or act_conflict)
    label = "unknown" if ab is None else ("yes" if ab else "no")

    verdict = {
        "ab": ab,
        "ab_label": label,
        "needs_review": needs_review,
        "ab_business": sum(1 for a in accepted if a.get("ab_scope") == "business"),
        "ab_citizen": sum(1 for a in accepted if a.get("ab_scope") == "citizen"),
        "n_ab_obligations": len(accepted),
        "n_field_disagreements": sum(1 for a in accepted
                                     if a.get("field_disagreements")),
        "n_needs_review": len(review),
        "act_conflict": act_conflict,
        "readers_failed": failed or None,
    }
    for name in names:
        rec = records[name] or {}
        verdict[f"act_relation_{name}"] = rec.get("act_relation")
        verdict[f"n_obligations_{name}"] = len(rec.get("obligations") or [])
        verdict[f"n_quotes_rejected_{name}"] = rec.get("n_quotes_rejected", 0)
    for label, n in near_miss.items():
        verdict[f"near_miss::{label}"] = n

    return {"verdict": verdict, "review": review}
