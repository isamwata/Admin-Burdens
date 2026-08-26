"""The reader nodes: two models read the same act, independently.

Each reader is an `ObligationExtractor` from this package, so the retry policy,
the JSON parsing, the verbatim-quote validation and the AccountError handling
are the code that was already measured rather than a second implementation of
it. This module adds only what the graph needs: a node function per reader, and
a caller that can be substituted for a test.

Nothing here decides anything. A reader reports what the act text says; whether
an obligation is an administrative burden is decided later, in Python, by
`obligation_is_ab`.

The two readers never see each other's output. That was measured on 45 acts:
showing the second model the first model's list recovered only 9% of the
obligations that mattered, because the second model stops reading and starts
reacting.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

import pandas as pd

from .main import (SEEDLESS_PREFIXES, STRICT_RESPONSE_SCHEMA, SYSTEM_PROMPT,
                   USER_TEMPLATE, ObligationExtractor, _openrouter_caller)
from .fingerprint import read_fingerprint

# The two readers of record. Names are the state keys the graph writes, and the
# `reader` field on every ledger row, so they are part of the data format and
# not just labels.
SOL = "openai/gpt-5.6-sol"
KIMI = "moonshotai/kimi-k3"


@dataclass(frozen=True)
class Reader:
    """One model, and the name its output is filed under."""

    name: str
    model: str
    max_tokens: int = 32000
    temperature: float = 0.0
    seed: Optional[int] = 7

    def __post_init__(self):
        # Anthropic rejects `seed` outright. Sending it costs the whole call, so
        # the model prefix decides rather than the caller remembering.
        if self.model.startswith(SEEDLESS_PREFIXES):
            object.__setattr__(self, "seed", None)

    @property
    def fingerprint(self) -> str:
        """Identity of this reader's paid work. See fingerprint.read_fingerprint."""
        return read_fingerprint(
            model=self.model, system_prompt=SYSTEM_PROMPT,
            user_template=USER_TEMPLATE, schema=STRICT_RESPONSE_SCHEMA,
            temperature=self.temperature, seed=self.seed,
            max_tokens=self.max_tokens)


READERS = (Reader(name="sol", model=SOL), Reader(name="kimi", model=KIMI))


# A caller takes (system, user) and returns the raw model reply. Substituting
# one is how this module is tested without spending anything.
CallerFactory = Callable[[Reader], Callable[[str, str], str]]


def openrouter_factory(api_key: str | None = None) -> CallerFactory:
    """The real thing. `api_key` is passed explicitly rather than read from the
    environment, because in Mage it comes from a secret rather than a file."""

    def factory(reader: Reader) -> Callable[[str, str], str]:
        return _openrouter_caller(
            reader.model, api_key=api_key, max_tokens=reader.max_tokens,
            temperature=reader.temperature, seed=reader.seed)

    return factory


def read_one(reader: Reader, row, caller_factory: CallerFactory,
             feedback: str = "") -> dict:
    """One reader, one act. Returns the ledger record; never raises for a
    per-document failure, and always raises AccountError.

    The AccountError distinction is not academic. A previous run exhausted its
    credit at document 16 and then ground through 230 more, spending three
    futile calls and six seconds of backoff on each to record 226 identical
    failures. That must abort the batch, not be logged per act.
    """
    caller = caller_factory(reader)
    if feedback:
        # Appended to the user message rather than the system prompt, so the
        # correction sits next to the document it is about and the system prompt
        # stays byte-identical. That matters: prompt_sha256 is computed from the
        # system prompt and the template, and a retry must not look like a
        # different run.
        base = caller

        def caller(system: str, user: str, _base=base, _fb=feedback) -> str:
            return _base(system, user + _fb)

    extractor = ObligationExtractor(model=reader.model, caller=caller)
    rec = extractor.extract_one(row)
    rec["reader"] = reader.name
    rec["read_fingerprint"] = reader.fingerprint
    return rec


def make_node(reader: Reader, caller_factory: CallerFactory,
              max_revisions: int = 0):
    """A LangGraph node for one reader, which re-reads on request.

    `max_revisions` is the number of times this reader may be asked again after
    a failed validation. Zero by default, because every retry is a paid call and
    a silent one: the cost of a run would depend on output quality rather than on
    the number of acts.
    """

    def node(state: dict) -> dict:
        row = pd.Series(state["row"])
        prior = (state.get("validation") or {}).get(reader.name) or {}
        attempts = int(prior.get("attempts") or 0)
        feedback = prior.get("feedback") or "" if attempts else ""

        rec = read_one(reader, row, caller_factory, feedback=feedback)
        rec["attempts"] = attempts + 1
        rec["revised"] = bool(feedback)
        # Why the previous attempt was rejected, carried into the record that
        # replaces it. Without this the ledger says a reading was re-asked but
        # not what was wrong with the first try, and "which vocabulary do the
        # models get wrong most often" becomes unanswerable after the fact.
        if feedback:
            rec["rejected_before"] = list(prior.get("problems") or [])

        kept = len(rec.get("obligations") or [])
        rejected = rec.get("n_quotes_rejected", 0)
        detail = f"  ERROR {str(rec['error'])[:60]}" if rec.get("error") else ""
        again = f"  (re-read {attempts + 1} of {max_revisions + 1})" if attempts else ""
        print(f"    {reader.name:<5}: {kept} kept, {rejected} quote-rejected"
              f"{detail}{again}", flush=True)
        return {reader.name: rec}

    node.__name__ = f"read_{reader.name}"
    return node



