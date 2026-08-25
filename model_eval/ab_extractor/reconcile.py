"""Comparing what the two readers found. No model, and free to re-run.

The rule the whole design rests on: two models read every act independently, a
deterministic step compares them, and anything they disagree about goes to a
human. This is that step.

It applies `obligation_is_ab` to decide WHICH obligations to compare, because
comparing everything both readers returned would drown the queue in 2.x
obligations that were never candidates for administrative burden. The act-level
verdict and the near-miss probes are the next block's job; this one only decides
what agrees with what.

Everything here derives from the ledger, so a change to any of it costs nothing
to re-apply: re-run this block and the next, and no model is called.
"""

from __future__ import annotations

from typing import Sequence

from .main import obligation_is_ab
from .matching import disagreements, pair


def ab_obligations(record: dict) -> list[dict]:
    """The obligations in one reader's record that pass the SCM test.

    `ab_scope` is carried through because SCM 2004 figure 1 sends a non-business
    obligation to "AB, but not for businesses" rather than to "no AB". A citizen
    duty is a burden; it is simply outside the business reduction programme, so
    the scope is recorded rather than collapsed.
    """
    out = []
    for o in (record.get("obligations") or []):
        is_ab, _reason, scope = obligation_is_ab(o, record.get("act_relation"))
        if is_ab:
            out.append({**o, "ab_scope": scope})
    return out


def reconcile(records: dict[str, dict],
              order: Sequence[str] | None = None) -> dict:
    """Compare two readers' records for one act.

    `records` maps reader name to that reader's ledger record. Exactly two
    readers are expected; the field names in the output are theirs.

    ORDER IS SIGNIFICANT. The first reader is the primary: an accepted row
    carries ITS field values, and the second contributes its quote plus the
    record of where they disagreed. So `("sol", "kimi")` and `("kimi", "sol")`
    produce the same pairing but different `io_id`, `cost_category` and
    `duty_bearer_kind` on the accepted rows, whenever the two readers differed.

    Sorting the names instead of honouring the caller's order therefore silently
    changes which reader's classification is authoritative. `order` is explicit
    for that reason; without it the dict's own order is used, never sorted.

    Returns accepted (both readers found it and both called it a burden),
    review (only one did), and act_conflict (the readers disagree about what
    kind of act this is).
    """
    names = list(order) if order else list(records)
    missing = [n for n in names if n not in records]
    if missing:
        raise ValueError(f"order names readers with no record: {missing}")
    if len(names) != 2:
        raise ValueError(
            f"reconcile compares exactly two readers, got {names}. A single "
            f"reader cannot be reconciled: there is nothing to agree with.")
    a_name, b_name = names
    a_rec, b_rec = records[a_name], records[b_name]

    a_ab, b_ab = ab_obligations(a_rec), ab_obligations(b_rec)
    pairs, a_only, b_only = pair(a_ab, b_ab)

    # act_relation feeds obligation_is_ab, so when the readers differ there an
    # identical quote can be a burden for one and not for the other. Report that
    # once at the act level rather than blaming each obligation for it.
    a_rel, b_rel = a_rec.get("act_relation"), b_rec.get("act_relation")
    act_conflict = ({a_name: a_rel, b_name: b_rel} if a_rel != b_rel else None)
    shared_reason = ("act_relation differs, so the burden test ran differently "
                     "for the two readers" if act_conflict else None)

    accepted = [{
        **o_a,
        "found_by": "both",
        f"{b_name}_quote": o_b.get("quote"),
        f"{b_name}_ab_scope": o_b.get("ab_scope"),
        "field_disagreements": disagreements(o_a, o_b, (a_name, b_name)),
    } for o_a, o_b in pairs]

    review = [{**o, "found_by": f"{a_name} only",
               "why_review": shared_reason
               or f"{b_name} did not classify this as a burden"}
              for o in a_only]
    review += [{**o, "found_by": f"{b_name} only",
                "why_review": shared_reason
                or f"{a_name} did not classify this as a burden"}
               for o in b_only]

    return {
        "accepted": accepted,
        "review": review,
        "act_conflict": act_conflict,
        "readers": [a_name, b_name],
        "n_obligations": {a_name: len(a_rec.get("obligations") or []),
                          b_name: len(b_rec.get("obligations") or [])},
        "n_ab": {a_name: len(a_ab), b_name: len(b_ab)},
    }
