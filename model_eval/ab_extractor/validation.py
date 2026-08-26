"""Acceptance checks on one reader's output, and the feedback for a retry.

This is the pattern LangGraph's prebuilt ValidationNode implements: validate the
model's structured output against the schema, and re-prompt with the errors
rather than accepting something malformed. ValidationNode itself does not fit
here, because it reads tool calls off an AIMessage and these readers use
`response_format` over plain HTTP and carry dicts in graph state. So the shape is
borrowed and the mechanism is ours.

It deliberately does NOT re-check the taxonomy codes. `validate()` has already
done that, and coerced anything outside the vocabulary: an unknown io_id becomes
IO-oth, an unknown cost category becomes none, an unrecognised admin action is
dropped. Repeating that logic here would give two places for it to drift.

What this reads instead is the record of those coercions. `n_fields_coerced`
counts how many values the model invented, `n_quotes_rejected` how many quotes
could not be found in the act, and `n_contradictions` how many obligations
asserted things that cannot both be true. Those counters are the evidence that a
reading is unreliable, and they exist precisely because the coercion would
otherwise be silent.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# A reading with a worse quote rejection rate than this has stopped quoting the
# act and started paraphrasing it. The figure is the documented review
# threshold, not a measured optimum; set it from the observed distribution once
# a full run exists.
MAX_QUOTE_REJECT_RATE = 0.34

# Any value outside the taxonomy is a real error: the vocabularies are in the
# prompt, so inventing a code means the model was not reading them.
MAX_FIELDS_COERCED = 0

# A contradiction is a claim that cannot be true as stated, e.g. category 1.1 on
# a public body. Worth one retry, because it is usually a slip rather than a
# considered position.
MAX_CONTRADICTIONS = 0


@dataclass
class Check:
    """Whether a reading is acceptable, and what to tell the model if not."""

    ok: bool
    problems: list[str] = field(default_factory=list)
    counters: dict = field(default_factory=dict)

    @property
    def feedback(self) -> str:
        """The retry instruction, or an empty string when there is nothing wrong.

        Written as a correction rather than a restatement of the rules. The rules
        are already in the system prompt and repeating them has not worked; what
        the model has not seen is what it just got wrong.
        """
        if self.ok:
            return ""
        lines = "\n".join(f"  - {p}" for p in self.problems[:12])
        more = ("\n  - ... and more of the same"
                if len(self.problems) > 12 else "")
        return (
            "\n\n--- YOUR PREVIOUS ANSWER WAS REJECTED ---\n\n"
            "You answered this document already and the answer did not pass "
            "validation. The problems were:\n\n"
            f"{lines}{more}\n\n"
            "Answer the whole document again. Do not try to patch your previous "
            "answer; you are not shown it. Two things to be careful of:\n\n"
            "  - Every code must come from the lists in your instructions. Do "
            "not invent an io_id, a cost category, an AH code, a duty_origin, a "
            "source_kind or a national_role.\n"
            "  - Every quote must be copied character for character from the "
            "document above. If you cannot copy an exact span for an "
            "obligation, omit that obligation.\n")


def check(rec: dict,
          max_quote_reject_rate: float = MAX_QUOTE_REJECT_RATE,
          max_fields_coerced: int = MAX_FIELDS_COERCED,
          max_contradictions: int = MAX_CONTRADICTIONS) -> Check:
    """Judge one reader's record.

    An `error` is not a validation failure and is not retried here: the transport
    already retries, an AccountError must abort the batch, and the circuit
    breaker handles a reader failing repeatedly. Retrying it here would multiply
    all three.
    """
    counters = {
        "n_obligations_kept": rec.get("n_obligations_kept") or 0,
        "n_quotes_rejected": rec.get("n_quotes_rejected") or 0,
        "quote_reject_rate": float(rec.get("quote_reject_rate") or 0.0),
        "n_fields_coerced": rec.get("n_fields_coerced") or 0,
        "n_contradictions": rec.get("n_contradictions") or 0,
    }
    if rec.get("error") is not None:
        return Check(ok=True, counters=counters)

    problems: list[str] = []
    if counters["n_fields_coerced"] > max_fields_coerced:
        problems.append(
            f"{counters['n_fields_coerced']} field value(s) were not in the "
            f"taxonomy and had to be replaced")
    if counters["n_quotes_rejected"] and (
            counters["quote_reject_rate"] > max_quote_reject_rate):
        problems.append(
            f"{counters['n_quotes_rejected']} quote(s) could not be found in "
            f"the document, which is {counters['quote_reject_rate']:.0%} of the "
            f"obligations you returned")
    if counters["n_contradictions"] > max_contradictions:
        problems.append(
            f"{counters['n_contradictions']} obligation(s) contradict "
            f"themselves")

    # The per-obligation messages name the offending value, which is far more
    # useful to a model than the counts alone.
    if problems:
        problems += [p for p in (rec.get("problems") or [])][:10]

    return Check(ok=not problems, problems=problems, counters=counters)
