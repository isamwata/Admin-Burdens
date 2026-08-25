"""The per-act graph: two readers in parallel, then a fan-in.

The graph owns the reading and nothing else. Reconciling the two readers and
applying the Standard Cost Model rules are separate steps, run as their own Mage
blocks, because they have the opposite volatility to this one: reading is
expensive and final, the rules are free and will keep changing. Anything derived
from a reading can be recomputed from the ledger without calling a model.

So this graph deliberately stops at `collect`. It does not decide whether an act
creates an administrative burden.

Why a graph at all for two calls: the fan-out is free here, but the corpus graph
in chapter 13 hangs off this same shape, and a node is where a retry policy and
a checkpointer attach.
"""

from __future__ import annotations

from typing import Sequence

from langgraph.graph import END, START, StateGraph
from typing_extensions import TypedDict

from .readers import READERS, CallerFactory, Reader, make_node


class ActState(TypedDict, total=False):
    """State for one act.

    Each reader writes its own key, named for the reader, which is why no
    reducer is needed: two nodes running at once never touch the same channel.
    `records` is the fan-in, and it is written by one node after both readers
    have finished.

    Note that an empty input dict is not a valid invocation. LangGraph raises
    InvalidUpdateError if the input writes to no channel at all, so `numac` and
    `row` are always supplied.
    """

    numac: str
    row: dict
    sol: dict
    kimi: dict
    records: list


def build_act_graph(caller_factory: CallerFactory,
                    readers: Sequence[Reader] = READERS):
    """Compile the act graph.

    `caller_factory` is injected rather than constructed here so the graph can
    be exercised end to end without spending anything: pass a factory that
    returns canned replies and every node, edge and fan-in still runs.
    """
    if not readers:
        raise ValueError("An act graph needs at least one reader.")

    builder = StateGraph(ActState)
    names = [r.name for r in readers]

    for reader in readers:
        builder.add_node(f"read_{reader.name}", make_node(reader, caller_factory))

    def collect(state: ActState) -> dict:
        """Gather the readers' records into one list, in a stable order.

        Ordered by the reader sequence rather than by completion, so a ledger
        written from this is byte-identical between runs where the models
        answered in a different order.
        """
        return {"records": [state[n] for n in names if state.get(n)]}

    builder.add_node("collect", collect)

    for reader in readers:
        builder.add_edge(START, f"read_{reader.name}")
        builder.add_edge(f"read_{reader.name}", "collect")
    builder.add_edge("collect", END)

    return builder.compile()
