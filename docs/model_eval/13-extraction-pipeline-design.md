# 13. Extraction pipeline design

This chapter is the build specification for large-scale extraction. It names
every component, says what each one is allowed to decide, and describes the
extraction itself as a LangGraph graph. The evidence behind the choices is in
[chapter 12](12-extraction-architecture.md) and is not repeated here.

## The architecture in one page

Acts arrive already in **PostgreSQL**, scraped from the Belgisch Staatsblad and
filtered by the legacy classifier to those it predicted as burdens with
certainty of 0.75 or higher. **MageAI** owns the batch around them: scheduling,
moving data between stages, retries and backfills. It does not know how an act
is read.

Inside one Mage block sits the extraction, built as a **LangGraph** graph. Two
models read every act independently, **GPT-5.6 Sol** and **Kimi K3**, and a
deterministic step compares what they found. The verdict is then computed in
plain Python by `obligation_is_ab()` from the fields the models supplied. No
model decides whether an act creates an administrative burden.

Results are written twice. **Neo4j** holds the knowledge graph, where an act has
articles and an article has obligations. A second **PostgreSQL** database holds
the same results relationally for analysis, APIs and web applications.

| Layer | Technology | Role |
|---|---|---|
| Source | PostgreSQL | acts from the Staatsblad, classifier-filtered |
| Orchestration | MageAI | scheduling, data movement, retries, backfills |
| Extraction | LangGraph | the per-act two-reader graph |
| Reading | GPT-5.6 Sol, Kimi K3 | report what the act text says |
| Decision | Python, `obligation_is_ab()` | whether an obligation is a burden |
| Graph store | Neo4j | act, article and obligation, plus similarity |
| Structured store | PostgreSQL | relational output for analysis and APIs |
| Review | Excel workbook | the `needs_review` queue |

The source database, the classifier filter and the Standard Cost Model engine
already exist. MageAI, Neo4j, LangGraph and the second reader are the proposal.

One rule governs the whole design. **Two models read every act independently, a
deterministic step compares them, and anything they disagree about goes to a
human.** The next page is the project's own sketch, which section 13.1 redraws.

![Original drawio system diagram](comparison_report/figures/pipeline/system-diagram-1.png)

<!-- attach-source-diagram -->

---

## 13.1 Where this pipeline sits

Extraction is one stage inside a larger system. The acts are already in a
database, and the results are needed by more than one consumer. This is the
whole flow.

```mermaid
flowchart TD
    DB[("<b>administrative burdens</b><br/><i>Postgres</i><br/>acts from the Staatsblad")]

    subgraph MAGE["MageAI workflow: the data processing engine"]
        direction TB
        C["<b>clean and zone split</b>"]
        X["<b>extraction</b><br/><i>the LangGraph act graph,<br/>section 13.4</i>"]
        V["<b>SCM decision engine</b><br/><i>obligation_is_ab()</i>"]
        C --> X --> V
    end

    KG[("<b>knowledge graph</b><br/>act, article, obligation")]
    OUT[("<b>administrative burdens output</b><br/><i>Postgres</i>")]
    R1["RIA project"]
    R2["Only Once Compliance"]
    R3["web apps and APIs"]

    DB -->|"classifier predicted 1,<br/>certainty >= 0.75"| C
    V --> KG
    V --> OUT
    KG --> R1
    KG --> R2
    OUT --> R3

    style X fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style V fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

The redrawing above is faithful to the sketch on the previous page, with three
things made explicit that the sketch leaves implicit.

**The source filter is drawn on the edge.** The sketch notes in prose that acts
are selected where the classifier predicted 1 with certainty of 0.75 or higher.
Putting it on the arrow matters, because everything downstream inherits it and
it is the single largest caveat on any total this system produces.

**The data processing engine is opened up.** The sketch shows one box covering
cleaning, classification, JSON extraction and the burden decisions. Sections
13.3 to 13.9 are the inside of that box, and the boundary between what a model
decides and what Python decides runs through the middle of it.

**Mage and LangGraph are placed in separate layers.** The sketch names MageAI as
the workflow engine. The extraction graph sits inside one of its blocks rather
than beside it.

**Mage orchestrates. LangGraph reasons.** The two are not competing choices,
they own different layers. Mage runs the batch: it reads from Postgres on a
schedule, moves data between stages, writes to both stores, and handles
backfills, retries and monitoring. LangGraph runs the per-act extraction graph
described in the rest of this chapter. In practice a Mage transformer block
invokes the compiled LangGraph graph for each act, and everything in sections
13.3 to 13.9 sits inside that one block.

Keeping the boundary sharp matters. Mage should not know how two readers are
reconciled, and LangGraph should not know where the output is stored.

### The two output stores

The results are written twice, in two shapes, because two kinds of question are
asked of them.

The **knowledge graph** holds the natural structure of the material. An act has
articles, and an article has obligations.

```mermaid
flowchart TD
    A(("act")) --> B1(("article"))
    A --> B2(("article"))
    A --> B3(("article"))
    B1 --> O1(("OB"))
    B2 --> O2(("OB"))
    B2 --> O3(("OB"))
    B3 --> O4(("OB"))

    style A fill:#e8b4b8,stroke:#8b5a5f
    style B1 fill:#c3e0c8,stroke:#5a8b62
    style B2 fill:#c3e0c8,stroke:#5a8b62
    style B3 fill:#c3e0c8,stroke:#5a8b62
```

This shape answers questions that are awkward in rows. When a new act arrives,
it can be processed for obligations and then compared semantically against
articles that already exist, so a reviewer sees precedents rather than a blank
form. The RIA project and Only Once Compliance both read from here.

The **structured store** holds the same results relationally, for analysis, for
APIs and for web applications. The obligation table this project already
produces maps onto it directly: one row per obligation, carrying the numac, the
provision, the verbatim quote and the five classification fields.

### One caveat that the diagram hides

The source is filtered to acts the legacy classifier predicted as burdens with
certainty of 0.75 or higher. Everything downstream inherits that filter.

This means the corpus contains **no acts the classifier rejected**, so nothing
in this pipeline measures how many burdens the classifier misses. The numbers in
this chapter describe how well the pipeline reads the acts it is given. They say
nothing about the acts it never sees. Any figure presented as a count of
administrative burdens in Belgian legislation has to carry that qualification.

---

## 13.2 The shape of the problem

The workload is a batch job. One thousand acts, no user waiting, a fixed
sequence of steps, and a hard requirement that every verdict can be reproduced
and explained.

LangGraph draws a distinction between workflows and agents. A workflow has
predetermined code paths. An agent decides its own path. **This pipeline is a
workflow.** No model chooses what happens next. Models supply facts about the
text, and Python decides what those facts mean.

That is not a limitation to grow out of. It is the property that makes the
output auditable, and it should be defended if anyone later proposes a node that
picks its own next step.

LangGraph is still the right home for it. The framework describes itself as a
way to "mix deterministic, hand-coded steps with LLM-driven agentic steps in the
same graph", and that mixture is exactly what this pipeline is. Four of its six
node types contain no model at all.

---

## 13.3 Two graphs, not one

Work is split across two levels. The outer graph walks the corpus. The inner
graph processes one act and knows nothing about any other act.

```mermaid
flowchart TD
    S([START]) --> L["<b>load_corpus</b><br/><i>read parquet, select strata</i>"]
    L --> D{{"<b>dispatch</b><br/><i>Send() one per act</i>"}}
    D -->|Send| A1["<b>act_graph</b><br/>2025000028"]
    D -->|Send| A2["<b>act_graph</b><br/>2025001089"]
    D -->|Send| A3["<b>act_graph</b><br/>... 1,000 acts"]
    A1 --> C["<b>collect</b><br/><i>reducer appends</i>"]
    A2 --> C
    A3 --> C
    C --> W["<b>write_workbook</b>"]
    W --> E([END])

    style D fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style C fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

`dispatch` uses the Send API. It returns one `Send` object per act, and
LangGraph runs those act graphs in parallel. This replaces the thread pool the
current sweep script manages by hand.

`collect` needs a reducer, because many act graphs write to the same key at
once. Without one, the last writer wins and every other act is lost.

```python
from typing import Annotated
from operator import add
from typing_extensions import TypedDict

class CorpusState(TypedDict):
    numacs: list[str]
    records: Annotated[list[dict], add]   # every act appends
    failures: Annotated[list[dict], add]
```

---

## 13.4 The act graph

```mermaid
flowchart TD
    S([START]) --> P["<b>prepare</b><br/><i>clean text, zone split</i>"]
    P --> SOL["<b>read_sol</b><br/>GPT-5.6 Sol"]
    P --> KIM["<b>read_kimi</b><br/>Kimi K3"]
    SOL --> VS{"<b>validate_sol</b><br/><i>taxonomy, quotes</i>"}
    KIM --> VK{"<b>validate_kimi</b><br/><i>taxonomy, quotes</i>"}
    VS -.->|"re-ask"| SOL
    VK -.->|"re-ask"| KIM
    VS --> R["<b>reconcile</b><br/><i>plain Python, no model</i>"]
    VK --> R
    R --> V["<b>scm_verdict</b><br/><i>obligation_is_ab()</i>"]
    V --> W["<b>write_ledger</b><br/><i>append-only JSONL</i>"]
    W --> E([END])

    style SOL fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style KIM fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style VS fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style VK fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style R fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style V fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

`read_sol` and `read_kimi` both have an edge from `prepare`, so LangGraph places
them in the same super-step and runs them concurrently. Neither node reads the
other's output. This is the single most important property in the design, and
section 13.6 gives the measurement that justifies it.

Each reader is followed by a gate. A model asked for nineteen input-output types
and forty-seven administrative actions will occasionally return a plausible code
that is not one of them, or quote a sentence that is not in the act. The gate
asks whether the reading is usable before anything downstream treats it as
evidence, and it is a free node: it calls no model, only inspects what came
back.

The pattern is the one LangGraph packages as `ValidationNode`, which validates
structured output and re-prompts with the errors. That class is not used
directly. It reads tool calls off an `AIMessage`, and these readers request
`response_format` over plain HTTP and carry dicts in state, so adopting it would
mean rewriting the paid reader path onto LangChain chat models to gain a
conditional edge and twenty lines of comparison.

The gate does not re-derive the taxonomy rule. `validate()` already coerces any
value outside the vocabulary and counts what it replaced, so the gate reads those
counters. Two places deriving the same rule would be two places for it to drift.

What follows a failure is a cost decision rather than a quality one. A revision
is another paid call, so a run with revisions on costs an amount that depends on
how well the models happen to answer rather than on how many acts there are. The
default is therefore zero revisions: a failed reading is kept, and the gate's
verdict is written onto the record rather than left in graph state, because
everything downstream reads the ledger and not the graph. The record carries
`validated`, the problems in `validation_problems`, and `accepted_unvalidated`
where the revisions ran out. Where a revision did happen, `rejected_before` says
what was wrong with the answer it replaced.
A reading known to be shaky is worth more than no reading, provided the doubt
travels with it. Where a revision is allowed, the errors are appended to the user
message and not to the system prompt, so `prompt_sha256` and therefore
`read_fingerprint` do not change: it is still the same question about the same
act, and so still comparable to every other reading in the ledger.

The readers write to separate state keys, so no reducer is needed and no update
is lost.

```python
class ActState(TypedDict):
    numac: str
    text: str
    act_relation: str
    sol: list[dict]        # written only by read_sol
    kimi: list[dict]       # written only by read_kimi
    accepted: list[dict]
    review: list[dict]
    verdict: dict
```

Node ownership of state keys is the discipline that keeps the graph readable. If
two nodes ever need the same key, that is a signal to add a reducer and to write
down why.

---

## 13.5 What each node is allowed to decide

| Node | Model | Decides |
|---|---|---|
| `load_corpus` | no | which acts are in scope |
| `dispatch` | no | nothing, it only fans out |
| `prepare` | no | text cleaning and zone splitting |
| `read_sol` | yes | what the text says |
| `read_kimi` | yes | what the text says |
| `validate_sol`, `validate_kimi` | no | whether a reading is usable, and whether to re-ask |
| `reconcile` | no | which obligations agree |
| `scm_verdict` | no | whether an obligation is a burden |
| `write_ledger` | no | nothing, it records |
| `collect` | no | nothing, it appends |
| `write_workbook` | no | presentation |

Two of twelve nodes call a model, and both are confined to reporting what the act
text contains. The administrative burden verdict is computed by
`obligation_is_ab()` in Python, from fields the models supplied. That boundary
is the reason a reviewer can be told exactly why any obligation was rejected.

---

## 13.6 Why the readers must not see each other

The obvious cheaper design is to run one model, then show the second model that
output and ask only what is missing. It was tested on all 45 judge-graded acts
and it fails.

Anchored Kimi recovered **1 of the 11** confirmed obligations that blind Kimi
found and Sol missed. That is a 9% recovery rate.

The failure was not the expected one. Anchoring did not produce agreement.
Anchored Kimi proposed **151 candidates** where blind Kimi found 26, and only 19
survived the rule engine. Being shown Sol's list sent it hunting for things
unlike what Sol had found, and it drifted away from the real duties while
producing six times the volume.

Every quote it produced was verbatim. All 151 of them. Quote checking would not
have caught any of this.

So the parallel edges in 13.4 are not a performance choice. They are the reason
the pipeline reaches 88% duty recall instead of 75%.

---

## 13.7 The reconcile node

`reconcile` contains no model. Quote matching is normalisation plus containment,
the same check the validator already applies. A model call here would add cost
and remove determinism from a comparison that is exact.

```mermaid
flowchart TD
    O["an obligation"] --> Q{"quoted by<br/>both readers?"}
    Q -->|no| REV1["<b>needs_review</b><br/>one reader only<br/><i>43 of 55 queue items</i>"]
    Q -->|yes| C{"both classify<br/>it as AB?"}
    C -->|yes| ACC["<b>auto-accept</b><br/><i>94% precision</i>"]
    C -->|no| REV2["<b>needs_review</b><br/>classification dispute<br/><i>12 of 55 queue items</i>"]

    style ACC fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style REV1 fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style REV2 fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

Measured on the 45 judged acts:

| Bucket | Duties | Judge-confirmed | Precision |
|---|---:|---:|---:|
| Found by both, auto-accepted | 35 | 33 | **94%** |
| Sol only, review | 29 | 13 | 45% |
| Kimi only, review | 26 | 11 | 42% |

The auto-accepted set is 94% precise. The cost is a queue of about 1.2 items per
act, so 1,000 acts produces roughly 1,200 items at 44% precision. A reviewer
will reject most of what they see. That is the price of the recall and it needs
a person budgeted against it.

**No adjudicator node.** Two attempts to automate this step were measured and
both failed. A second model ruling on the first model's additions accepted 73%
of genuine duties and 71% of sentences the judge ruled were not obligations,
which is no discrimination at all. Chapter 12 has the detail.

---

## 13.8 The reader nodes

Each reader node is a small tool loop. The model asks for a tool, the tool runs
in Python, the result goes back, and the loop ends when the model returns its
obligations.

```mermaid
flowchart LR
    IN([act text]) --> M["<b>model call</b>"]
    M --> T{"tool<br/>requested?"}
    T -->|verify_quote| VQ["exact match<br/>against act text"]
    T -->|search_act| SA["regex for<br/>modal markers"]
    T -->|get_provision| GP["one article,<br/>verbatim"]
    T -->|taxonomy_lookup| TL["IO and action<br/>definitions"]
    T -->|scm_dry_run| SD["obligation_is_ab()<br/><i>reasons only</i>"]
    VQ --> M
    SA --> M
    GP --> M
    TL --> M
    SD --> M
    T -->|no| OUT([obligations])

    style SD fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

| Tool | Purpose |
|---|---|
| `verify_quote` | Runs the real validator check and returns the hit or the nearest near miss. Turns quote rejection from a silent loss into an in-loop correction. Muse Spark lost 26% of its obligations at this gate and Mistral lost 15%. |
| `search_act` | Regex over the act. Recall in Dutch and French legal text runs through modal markers such as `moet`, `dient`, `is verplicht` and `binnen ... dagen`. |
| `get_provision` | Re-read one article verbatim instead of trusting what is still in context. |
| `taxonomy_lookup` | Ground the 19 information obligation types and 47 administrative actions in their definitions rather than in recall. |
| `scm_dry_run` | Runs the real `obligation_is_ab()` and returns the verdict and the rejection reasons. The model corrects the field. Python still owns the verdict. |

`scm_dry_run` is the one that fits this project rather than fighting it. The
model learns that a given field combination will be rejected, and why, so it can
re-read the act and correct the field. It never learns to argue about the
verdict, because the verdict is not its to make.

**Two cautions.** Section 13.6 showed a model producing 151 perfectly verbatim
quotes for mostly non-obligations, so `verify_quote` catches fabricated quotes
and nothing else. And every cost figure in this project assumes single-shot
calls. Qwen 3.8 Max already exhausted a 32,000 token budget with no tools at all
and returned nothing on four acts. Adopting tools means measuring cost again,
not extrapolating it.

---

## 13.9 Persistence, and what the ledgers are for

LangGraph checkpointers and the project's JSONL ledgers look like the same
thing. They are not, and both are kept.

| | Checkpointer | JSONL ledger |
|---|---|---|
| Purpose | resume a failed run | the audit record |
| Lifetime | until the run completes | permanent |
| Read by | LangGraph | `scm_verdict`, `comparison.py`, the workbook builders |
| Format | internal | one JSON object per act |

Use `PostgresSaver` in production and `SqliteSaver` locally, with `thread_id`
set to the numac so each act resumes independently. Keep `write_ledger` as a
node, because the ledger is a deliverable that outlives the run and existing
code reads it unchanged.

```python
from langgraph.checkpoint.postgres import PostgresSaver

graph = builder.compile(checkpointer=PostgresSaver.from_conn_string(DSN))
graph.invoke({"numac": numac, "text": text},
             config={"configurable": {"thread_id": numac}})
```

---

## 13.10 Human review is a round trip, not an interrupt

LangGraph offers `interrupt()`, which pauses a thread until a client resumes it.
It suits interactive approval. It does not suit this review process.

Reviewers here work in batches, in a spreadsheet, days after the run. Using
`interrupt()` would leave roughly 1,200 threads suspended across a 1,000 act
batch, waiting on people who are not at a console.

```mermaid
flowchart LR
    G["<b>graph run</b><br/><i>completes, does not pause</i>"] --> Q["needs_review rows<br/>in the workbook"]
    Q --> H["<b>reviewer</b><br/><i>days later, in Excel</i>"]
    H --> D["decisions file"]
    D --> I["<b>ingest run</b><br/><i>applies decisions</i>"]
    I --> F["final obligation<br/>register"]

    style H fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

The graph runs to completion and writes the queue. A separate short graph reads
the reviewer's decisions and applies them. Each stays simple, and neither holds
open state waiting on a human.

If review ever moves into an application where someone is actually present,
`interrupt()` becomes the better answer. Revisit it then.

---

## 13.11 Failure handling

Three failure modes are already known from the sweep and each needs a specific
answer.

| Failure | Seen in the sweep | Handling |
|---|---|---|
| A model cannot honour the schema | Muse Spark emitted 334 control characters | Circuit breaker at corpus level. Stop that reader after 5 consecutive failures with no success. |
| A model exhausts its token budget | Qwen returned nothing on 4 acts over 33,000 characters | Node retry policy, then record the error and continue. One act must not stop the run. |
| Transport error | occasional | Retry inside the caller, as now. |

The circuit breaker belongs in the outer graph, because it is a statement about
a reader across many acts and the act graph cannot see that.

One detail that already cost this project a full model evaluation. A ledger with
even one error makes pandas type the whole `error` column as `str` and fill the
empty cells with `NaN`, and `bool(nan)` is `True`. Use `record_error()` rather
than a plain truthiness test anywhere a ledger row is read. Chapter 11 section
11.10 has the full account.

---

## 13.12 Where the obligations actually go

Tracing all 179 judge-confirmed obligations through this design:

```mermaid
flowchart LR
    T["<b>179 confirmed<br/>obligations</b>"] --> A["both called it AB<br/><b>65</b> (36%)"]
    T --> B["one called it AB<br/><b>45</b> (25%)"]
    T --> C["both quoted it,<br/>neither called it AB<br/><b>48</b> (27%)"]
    T --> D["neither quoted it<br/><b>21</b> (12%)"]
    A --> AA["auto-accepted"]
    B --> BB["review queue"]
    C --> CC["near-miss flag<br/><i>now visible</i>"]
    D --> DD["not recoverable<br/>at this stage"]

    style AA fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style BB fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style CC fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

The third group is the important one. Those 48 obligations were quoted by both
readers and then classified away by both, so they never reached the queue and
were lost with no trace. One field explains almost all of it. Of the rejection
reasons on that population, 65 of 86 are `is_new_here=false`, and flipping that
one boolean requalifies 24 of 34.

`ab_blocked_only_by_inheritance()` now flags them. It changes no verdict. It
marks every obligation where that single contested boolean is the whole
difference, so the population a false negative hides in is visible to a
reviewer. Across the sweep this flags 82 obligations for Sol over 34 acts, and
raises the review rate from 8% to 29% of acts.

---

## 13.13 Cost

| Item | Per 1,000 acts |
|---|---:|
| GPT-5.6 Sol | $57 |
| Kimi K3 | $127 |
| **Total, single-shot** | **$184** |
| With prompt caching and batch | about $110 |

Sol alone would cost $57. The second reader roughly triples the bill and buys
duty recall, moving it from 75% to 88%. It does not improve act-level accuracy
at all, which stays at 76%.

That trade is worth making only if the deliverable is the obligation register
that feeds a P x Q cost estimate, where every missed duty removes a whole line
from the total. For an act-level screening flag it is not worth it.

Prompt caching is the first optimisation to reach for. The system prompt is
19.8 thousand characters, identical on every call, and about half of all input
tokens. Section 6 of the model selection report covers routing and batching.

The architecture sketch carries a note that a lot of money and time is being
spent on extraction. These are the figures that answer it.

### Checking these figures against a public calculator

A useful cross-check is the free browser calculator at
**https://tokencalculator.ai/**. Paste an act into it and it counts characters,
words and estimated input tokens, then compares the cost across providers. It is
a good tool for a quick order-of-magnitude answer and for showing a non-technical
reader how input length maps to money.

Two limits matter before anyone re-prices this pipeline with it.

**It does not carry the two models this design uses.** Its coverage is OpenAI,
Anthropic, Google Gemini, Perplexity, DeepSeek and Grok. Moonshot is not
included, so there is no Kimi K3 entry, and the flagship it lists for OpenAI is
GPT-5.2 rather than the 5.6 line. Where coverage does overlap the data is sound:
it lists Claude Opus 4.5 at $5.00 input and $25.00 output, which matches
Anthropic's own pricing page exactly.

**A text-based calculator cannot see reasoning tokens.** It estimates from the
text you paste, which is the visible half of the exchange. For the models here
the hidden half is the larger one. Measured with OpenRouter usage accounting on
one identical act:

| Model | Reasoning share of output tokens |
|---|---:|
| Grok 4.5 | 89% |
| Kimi K3 | 73% |
| GPT-5.6 Sol | 68% |
| Claude Fable 5 | 46% |
| Claude Opus 4.8 | 0% |

An estimate built from visible text alone therefore understates the output half
of the bill by roughly two to four times for every reasoning model in the sweep.

For those two reasons the figures in the table above stay authoritative. They
come from `probe_usage.py`, which reads real token counts, including reasoning,
from the provider. Use the calculator to sanity check an order of magnitude or
to price a model this project has not measured. Do not use it to re-cost the
production pair.

---

## 13.14 Build order

1. **Port the existing pipeline to the graph with no behaviour change.** Two
   reader nodes, `reconcile`, `scm_verdict`, `write_ledger`. Re-run the 45
   judged acts and confirm the numbers in 13.7 reproduce exactly. If they do
   not, the port is wrong and nothing further is trustworthy.
2. **Add the corpus graph**, the Send fan-out and the circuit breaker. Retire
   the hand-rolled thread pool.
3. **Add persistence**, `SqliteSaver` first, then `PostgresSaver`.
4. **Add the review round trip.**
5. **Add the tool loop last**, one tool at a time, starting with
   `verify_quote`. Re-measure cost after each, because tool round trips
   multiply reasoning tokens.

Step 1 is the one that matters. A port that changes the numbers has changed the
pipeline, and the evidence in chapter 12 would no longer describe what is
running.

---

## 13.16 What was actually built, and where it departs from this chapter

Written after the port. Five differences, each with the reason.

**The ledger holds readings, not verdicts.** This chapter puts `reconcile`,
`scm_verdict` and `write_ledger` inside the act graph. They were split out into
separate Mage blocks instead, because the two layers have opposite volatility:
reading is expensive and final, the rules are free and keep changing. With them
separated, editing `obligation_is_ab` is a free re-run over the ledger rather
than a run somebody has to be brave about. Section 13.9 already pointed this
way, listing `scm_verdict` as a consumer of the JSONL ledger.

**The graph stops at the readers.** `build_act_graph` holds the two reader nodes
and a fan-in, nothing else. The ledger write sits in the block loop rather than
in a node, which keeps the graph side-effect-free: every node and edge can be
exercised with a substituted caller, spending nothing.

**Resume is keyed on `(numac, reader, read_fingerprint)`.** Keying on numac
alone, as `ObligationExtractor._done()` does, is right for an interrupted run
and wrong after a prompt edit: it skips exactly the acts that need re-reading.

**The pairing asymmetry was a bug.** `same(a, b)` guarded the length of `b` but
not of `a`, so `MIN_QUOTE` applied in one direction only and whether two
obligations paired depended on which reader was passed first. Fixed before any
real reading existed, so there was no baseline to redo.

**The AB answer and the review flag are two columns, not one label.** `ab` is
true when both readers agreed on at least one administrative burden, false when
they agreed on none, and NULL only when a reader failed and there is no answer
to give. Whether a person should look at the act is recorded separately, because
an act can be a burden and still need review, and can be no burden and still
need review.

An earlier version collapsed these into a four-state label where
`needs_review` displaced `no`. That is worse than untidy: it removes acts from
the denominator of any burden rate. On the first five acts extracted it reported
one act as creating no burden when the answer was five.

**The output is the burden register, not a table of our own design.** The
register is thirteen normalised tables in the `admin_burden` schema, defined in
`admin_burden_storage_layers/structural_storage_layer` and deployed by its own
Alembic migration. It is better than the flat shape this chapter implies in two
ways worth recording:

  `obligation` stores EVERY claim a reader made, with `counts_as_ab`,
  `ab_scope` and `rule_reason` as columns. The near-miss population is
  first-class data rather than a probe bolted on afterwards, and because the
  rule engine's output is stored rather than recomputed on read, a later rule
  change cannot silently rewrite a past verdict.

  `duty` and `duty_claim` separate "this duty exists" from "these readers
  claimed it". That is the pairing modelled properly, and `duty_claim` is linked
  through `obligation.quote_norm`, a column the database generates with the same
  normalisation as `_norm()`.

`review_decision` keys on `(act_id, quote_norm)` rather than `duty_id`, because
duties are a per-run artefact and re-extracting would otherwise orphan every
human decision. That is the same insight as section 13.10's round trip, enforced
as a constraint instead of a convention.

---

## 13.15 What is still unresolved

**The 45 act truth set is the binding constraint on everything.** The model
ranking, the value of the second reader, and all five experiments rest on it.
The anchoring test also showed that it does not cover obligations only Kimi
found, because the judge's pool was built from Opus 4.8, Mistral and Opus 5
only. Extending it is worth more than any further architecture work.

**The targeted `is_new_here` audit is promising and unproven.** Asking Sol one
closed question about one field, with a verbatim evidence requirement, corrected
40% of its own errors while leaving 83% of its correct calls alone. Fisher exact
gives p = 0.24 at n = 33, which is consistent with chance. Until it is tested at
a larger size, use it to rank the review queue rather than to apply corrections.
Items it calls "created" are 67% precise against a 45% base rate.

**Not yet measured:** latency and rate limits at 1,000 acts, and the cost of the
tool loop.
