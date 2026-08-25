"""What a stored extraction depends on, as a short hash.

Two different questions get asked of a results table, and one hash cannot
answer both:

    "is this act's paid reading still valid?"      -> read_fingerprint
    "is this act's derived verdict still valid?"   -> rules_version

Keeping them apart is what makes a rule change cheap. Editing `obligation_is_ab`
invalidates every verdict and no reading, so the fix is to re-derive from the
ledger for nothing. Editing the prompt invalidates the readings too, and those
cost roughly $0.18 an act to replace.

Both are stamped on every row that is written. Without them a re-run after any
edit silently mixes two populations in one table and no later query can separate
them. That is not hypothetical here: the planned move of the attribution field
from `is_new_here` to `duty_origin` changes the prompt AND the rules, so rows
from either side of it are not comparable.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

# Bump when the meaning of a fingerprint changes rather than its inputs, so old
# rows are not silently treated as comparable to new ones.
FINGERPRINT_VERSION = 1


def _short(payload: Any) -> str:
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:12]


def read_fingerprint(*, model: str, system_prompt: str, user_template: str,
                     schema: dict, temperature: float = 0.0,
                     seed: int | None = 7,
                     max_tokens: int = 32000) -> str:
    """Identity of one reader's paid work.

    Everything that can change what the model returns for the same act. The
    prompt and template are hashed by content rather than by a version number
    somebody has to remember to increment.

    The act text is deliberately NOT in here. It is identified by numac, and a
    change to the act itself is a different act as far as this pipeline is
    concerned.
    """
    return _short({
        "v": FINGERPRINT_VERSION,
        "model": model,
        "system_prompt": hashlib.sha256(
            system_prompt.encode("utf-8")).hexdigest(),
        "user_template": hashlib.sha256(
            user_template.encode("utf-8")).hexdigest(),
        "schema": schema,
        "temperature": temperature,
        "seed": seed,
        "max_tokens": max_tokens,
    })


def rules_version(*modules: Any) -> str:
    """Identity of the deterministic layer, from the source of its modules.

    Hashing source rather than a hand-maintained number means nobody has to
    remember to bump it. The cost is that a comment change also changes the
    hash, which is the safe direction to be wrong in: it re-derives work that
    was free anyway.
    """
    import inspect
    return _short([inspect.getsource(m) for m in modules])
