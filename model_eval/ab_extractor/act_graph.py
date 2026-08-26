"""The per-act graph: readers in parallel, each behind a validation gate.

    START ──> read_sol  ──> validate_sol  ──┬─(retry)─> read_sol
          └─> read_kimi ──> validate_kimi ──┴─(ok)────> collect ──> END

The graph owns the reading and the acceptance check, and nothing else.
Reconciling the two readers and applying the Standard Cost Model rules are
separate Mage blocks, because they have the opposite volatility to this one:
reading is expensive and final, the rules are free and will keep changing.
Anything derived from a reading can be recomputed from the ledger without
calling a model. So this graph deliberately stops at `collect`, and decides
nothing about administrative burden.

The validation gate follows the pattern of LangGraph's prebuilt ValidationNode:
check the model's structured output, and re-prompt with the errors instead of
accepting something malformed. ValidationNode itself is not used, because it
reads tool calls off an AIMessage and these readers use `response_format` over
plain HTTP and carry dicts in state. Adopting it would mean rewriting the paid
reader path onto LangChain chat models to gain a mechanism that is a conditional
edge and twenty lines here.

What the gate checks is whether the taxonomy came back intact. `validate()` has
already coerced anything outside the vocabulary, so the gate reads the record of
those coercions rather than re-deriving them: a value the model invented, a quote
that is not in the act, an obligation that contradicts itself. See validation.py.

`max_revisions` defaults to zero. Every retry is a paid call, and with retries on
the cost of a run depends on output quality rather than on the number of acts.
Turn it on deliberately, and cap it.
"""

from __future__ import annotations

from typing import Sequence

from langgraph.graph import END, START, StateGraph
from typing_extensions import Annotated, TypedDict

from .readers import READERS, CallerFactory, Reader, make_node
from .validation import check


def _merge(left: dict | None, right: dict | None) -> dict:
    """Reducer for the validation channel.

    Needed because the validators run concurrently and write to one key. Without
    a reducer the last writer wins and the other reader's verdict is lost.
    """
    return {**(left or {}), **(right or {})}


class ActState(TypedDict, total=False):
    """State for one act.

    Each reader writes its own key, named for the reader, so two nodes running at
    once never touch the same channel. `validation` is the exception and carries
    a reducer for that reason.

    An empty input dict is not a valid invocation: LangGraph raises
    InvalidUpdateError when the input writes to no channel, so `numac` and `row`
    are always supplied.
    """

    numac: str
    row: dict
    sol: dict
    kimi: dict
    validation: Annotated[dict, _merge]
    records: list


def build_act_graph(caller_factory: CallerFactory,
                    readers: Sequence[Reader] = READERS,
                    max_revisions: int = 0,
                    **check_kwargs):
    """Compile the act graph.

    `caller_factory` is injected rather than constructed here so the whole graph
    can be exercised without spending anything: pass a factory returning canned
    replies and every node, edge and gate still runs.

    `check_kwargs` are forwarded to validation.check, so the thresholds are set
    by the caller rather than baked in.
    """
    if not readers:
        raise ValueError("An act graph needs at least one reader.")
    if max_revisions < 0:
        raise ValueError("max_revisions cannot be negative.")

    builder = StateGraph(ActState)
    names = [r.name for r in readers]

    for reader in readers:
        builder.add_node(f"read_{reader.name}",
                         make_node(reader, caller_factory, max_revisions))
        builder.add_node(f"validate_{reader.name}",
                         _make_validator(reader, max_revisions, check_kwargs))

    def collect(state: ActState) -> dict:
        """Gather the readers' records, in a stable order.

        Ordered by the reader sequence rather than by completion, so a ledger
        written from this is byte-identical between runs in which the models
        happened to answer in a different order.
        """
        return {"records": [state[n] for n in names if state.get(n)]}

    builder.add_node("collect", collect)

    for reader in readers:
        read, gate = f"read_{reader.name}", f"validate_{reader.name}"
        builder.add_edge(START, read)
        builder.add_edge(read, gate)
        builder.add_conditional_edges(
            gate, _make_router(reader.name, read),
            {read: read, "collect": "collect"})
    builder.add_edge("collect", END)

    return builder.compile()


def _make_validator(reader: Reader, max_revisions: int, check_kwargs: dict):
    """The gate for one reader. Judges, records, and decides nothing else."""

    def node(state: ActState) -> dict:
        rec = state.get(reader.name) or {}
        result = check(rec, **check_kwargs)
        attempts = int(rec.get("attempts") or 1)
        exhausted = attempts > max_revisions

        entry = {
            "ok": result.ok,
            "problems": result.problems,
            "counters": result.counters,
            "attempts": attempts,
            "feedback": result.feedback,
            # Accepted despite failing, because the retries are used up. The
            # record is kept either way: a reading we know to be shaky is worth
            # more than no reading, provided the doubt travels with it.
            "accepted_unvalidated": bool(not result.ok and exhausted),
        }
        # The gate's verdict has to travel on the record, not only in graph
        # state. The ledger is written from the records, and everything
        # downstream reads the ledger rather than this state, so a flag that
        # lives only here is a flag nobody downstream can act on. An `error`
        # record is left alone: check() passes it through without judging it, so
        # stamping it validated would be a claim the gate never made.
        stamped = None
        if rec and rec.get("error") is None:
            stamped = {**rec, "validated": result.ok}
            if not result.ok:
                stamped["validation_problems"] = result.problems
                if exhausted:
                    stamped["accepted_unvalidated"] = True

        if result.ok:
            if attempts > 1:
                print(f"    {reader.name:<5}: passed validation on attempt "
                      f"{attempts}", flush=True)
        elif exhausted:
            print(f"    {reader.name:<5}: FAILED validation and no retries "
                  f"left, keeping it flagged: {result.problems[0]}", flush=True)
        else:
            print(f"    {reader.name:<5}: failed validation, asking again: "
                  f"{result.problems[0]}", flush=True)
        out = {"validation": {reader.name: entry}}
        if stamped is not None:
            out[reader.name] = stamped
        return out

    node.__name__ = f"validate_{reader.name}"
    return node


def _make_router(name: str, read_node: str):
    """Route back to the reader while it has retries left, else on to collect."""

    def route(state: ActState) -> str:
        entry = (state.get("validation") or {}).get(name) or {}
        if entry.get("ok") or entry.get("accepted_unvalidated"):
            return "collect"
        return read_node

    route.__name__ = f"route_{name}"
    return route
