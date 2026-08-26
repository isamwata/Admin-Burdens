"""Deciding when two readers found the same duty.

The granularity rule asks each reader for "the span stating the core duty" out
of a parent article, so two readers can agree completely about a duty and still
quote different lengths of the same sentence. Without a containment test that
shows up as two review rows pointing at one obligation.

Nothing here calls a model, and nothing here decides whether an obligation is a
burden. It decides identity only.
"""

from __future__ import annotations

from .main import _norm

# Below this, a containment match is not evidence that two readers found the
# same duty. A ten character span can sit inside a dozen unrelated sentences.
MIN_QUOTE = 30

# Fields whose disagreement matters for the eventual P x Q. Two readers can both
# call something a burden and still differ here, and keeping only one reader's
# answer silently discards the disagreement.
COMPARED_FIELDS = ("io_id", "cost_category", "duty_bearer_kind",
                   "recipient_kind", "action", "frequency", "keep_available",
                   "is_new_here")

# Which field decides whether a burden is attributable to THIS act. Now
# duty_origin: three categories rather than a boolean, of which the first two
# are attributable. `is_new_here` is still read as a fallback for records
# extracted before duty_origin existed. See is_attributable in main.
ATTRIBUTION_FIELD = "duty_origin"


def same(a: str, b: str) -> bool:
    """Do these two normalised quotes point at the same span?

    Exact equality always counts. Containment counts only when the CONTAINED
    span is at least MIN_QUOTE characters, because that is the span carrying the
    evidence: a short fragment inside a long quote proves nothing.

    The length guard applies to both directions. It used to guard only `b in a`,
    which made the whole test asymmetric: a 12 character quote from one reader
    paired with a 250 character quote from the other, but not the other way
    round, so whether two obligations paired depended on which reader happened
    to be passed first. That inflated agreement, and agreement count is Q in the
    eventual P x Q.
    """
    if a == b:
        return True
    if len(a) >= MIN_QUOTE and a in b:
        return True
    return len(b) >= MIN_QUOTE and b in a


def key(o: dict) -> tuple:
    """Coarse identity, for when the two readers picked different spans.

    Same parent article, same duty bearer, same action is the same duty even if
    neither quote contains the other.
    """
    return (str(o.get("provision") or "").strip().lower(),
            _norm(o.get("duty_bearer") or ""),
            str(o.get("action") or "").strip().lower())


def pair(a_list: list[dict], b_list: list[dict]):
    """Greedy ONE-TO-ONE pairing. Returns (pairs, a_only, b_only).

    One to one matters. A membership test (`any(same(q, x) for x in b_q)`) let
    two near-identical obligations from one reader both match a single
    obligation from the other, so one duty was counted twice.
    """
    a_q = [_norm(o.get("quote") or "") for o in a_list]
    b_q = [_norm(o.get("quote") or "") for o in b_list]
    taken: set[int] = set()
    pairs, a_only = [], []
    for i, o_a in enumerate(a_list):
        hit = None
        for j, o_b in enumerate(b_list):
            if j in taken:
                continue
            if (a_q[i] and b_q[j] and same(a_q[i], b_q[j])) or key(o_a) == key(o_b):
                hit = j
                break
        if hit is None:
            a_only.append(o_a)
        else:
            taken.add(hit)
            pairs.append((o_a, b_list[hit]))
    return pairs, a_only, [o for j, o in enumerate(b_list) if j not in taken]


def disagreements(o_a: dict, o_b: dict, names: tuple[str, str]) -> dict | None:
    """Which compared fields the two readers answered differently.

    Keyed by reader name rather than by position, so a third reader does not
    silently overwrite the second.
    """
    a_name, b_name = names
    out = {f: {a_name: o_a.get(f), b_name: o_b.get(f)}
           for f in COMPARED_FIELDS if o_a.get(f) != o_b.get(f)}
    return out or None
