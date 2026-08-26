# 12. The two-reader extraction architecture

This chapter records the design for large-scale extraction, and the experiments
that produced it. Five things were tested. One worked, one is unproven, and
three were rejected on measured evidence. All of them are reproducible from
ledgers in `model_eval/data/`.

The short version: **two models read every act independently, a deterministic
step compares them, and anything they disagree about goes to a human.** Every
attempt to automate that last step has failed a measurement.

---

## 12.1 The pipeline

```mermaid
flowchart TD
    A["<b>0. clean and zone-split</b><br/><i>deterministic, existing</i>"]
    B["<b>1. GPT-5.6 Sol</b><br/><i>extracts, blind</i>"]
    C["<b>2. Kimi K3</b><br/><i>extracts, blind</i>"]
    D["<b>3. reconcile</b><br/><i>deterministic quote match</i>"]
    E["found by BOTH<br/><b>auto-accept</b>"]
    F["found by ONE<br/><b>needs_review</b>"]
    G["<b>4. obligation_is_ab()</b><br/><i>deterministic verdict</i>"]
    H["<b>5. workbook</b><br/>+ review queue"]

    A --> B & C
    B & C --> D
    D --> E & F
    E & F --> G --> H

    style B fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style C fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style F fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

Stages 1 and 2 run in parallel and **never see each other's output**. Section
12.4 explains why that is not negotiable.

Stage 3 is not a model. Quote matching is `_norm` plus containment, the same
check the validator already uses. Spending a model call on an exact comparison
would add cost and remove determinism from something that has neither problem.

Stages 0, 3, 4 and 5 contain no model at all. The models supply facts. Python
decides what those facts mean. That boundary is what makes every verdict
reproducible and every rejection explainable.

---

## 12.2 Why these two models

From the eight-model sweep in [chapter 11](11-model-sweep-grades.md):

| | Act accuracy | Duty recall | False positives | Cost per 1,000 |
|---|---:|---:|---:|---:|
| GPT-5.6 Sol | 76% | 75% | **0** | $57 |
| Kimi K3 | 69% | 78% | 3 | $127 |

They pair well because they fail differently. Sol is the only reader in the
sweep that never produced a false positive. Kimi has the best duty recall of any
held-out model. Running both and taking the union lifts duty recall from 75% to
88%, recovering 24 obligations Sol missed. Claude Fable 5 recovers a comparable
23, but costs $355 per 1,000, so Kimi is the better second reader on price.

The cascade buys completeness, not accuracy. Act-level accuracy does not move at
all: the union recovers 3 missed acts and introduces 3 false positives. What
improves is the obligation register, which is what a P x Q cost estimate
consumes. If the deliverable were an act-level screening flag, this architecture
would not be worth the extra cost.

Combined cost is roughly **$184 per 1,000 acts**, against $57 for Sol alone.
Prompt caching and batch processing should bring that to about $110, and both
are available on either routing option. See section 6 of the model selection
report.

---

## 12.3 The acceptance rule

An obligation is auto-accepted only when **both readers found it and both
classified it as an administrative burden**. Everything else is flagged
`needs_review`.

Measured on the 45 judge-graded acts:

| Bucket | Duties | Judge-confirmed | Precision |
|---|---:|---:|---:|
| Found by both, auto-accepted | 35 | 33 | **94%** |
| Sol only, review | 29 | 13 | 45% |
| Kimi only, review | 26 | 11 | 42% |

The auto-accepted set is 94% precise, which is the strongest precision figure
anywhere in this project. Requiring agreement buys real confidence.

The cost is queue volume: **1.2 items per act**. For 1,000 acts that is roughly
1,200 items at 44% precision, so a reviewer will reject a majority of what they
see. That is the price of the recall, and it needs a person budgeted against it.

### The queue is mostly not what it looks like

| Queue composition | Duties | Judge-confirmed |
|---|---:|---:|
| Both quoted the sentence, they differ on the fields | 12 | 8 (67%) |
| Only one model ever quoted it | 43 | 16 (37%) |

Only 12 of 55 are genuine arguments between two engaged parties. The rest are
cases where one model never saw the sentence and has no position to defend.

More generally, the models are far better at finding obligations than at
classifying them. Of the 179 confirmed duties, both readers quoted 65% of them
but both classified only 36% as administrative burdens. A reviewer looking at a
queue item is usually not being asked "does this duty exist" but "which of these
two classifications is right", with both readings and the quote in front of
them. The review sheet should be built for that question.

---

## 12.4 Blind reading is load-bearing

The obvious cheaper design is to run one model, then show the second model that
output and ask only what is missing. That turns the second pass into a short
delta pass. **It does not work.**

Tested on all 45 judged acts (`anchoring_test.py`). Anchored Kimi recovered
**1 of the 11** judge-confirmed duties that blind Kimi found and Sol missed, a
9% recovery rate.

The failure mode was not the expected one. Anchoring did not cause agreement.
Anchored Kimi proposed **151 candidates** where blind Kimi found 26, and only 19
survived the SCM rule. Being shown Sol's list did not make it agree, it made it
hunt for things unlike what Sol had found, and it drifted off the genuine duties
while producing six times the volume.

One detail matters for the tool design below: **151 of 151 quotes were
verbatim**. Zero were discarded. Kimi's quote discipline held perfectly while it
was proposing mostly non-obligations. Quote verification would not have caught
any of this.

---

## 12.5 What was rejected, and the evidence

| Design | Test | Result |
|---|---|---|
| Sequential, second model confirms the first | `anchoring_test.py`, 45 acts | 9% recovery of the duties that matter |
| A model adjudicates the other's additions | `sol_adjudicator_test.py`, 26 candidates | Accepted 73% of genuine duties and 71% of sentences the judge ruled were not obligations. No discrimination. |
| Regex on insertion language | 33 obligations | Fires on 40% of errors and 28% of correct rejections. 55% precision against a 45% base rate. Noise. |
| Two models debate the disagreements | not run | Only 12 of 55 queue items are disputes both models can argue about. The other 43 are the regime where the two tests above already failed. |

Two findings from these are worth carrying forward beyond this project.

**A model's precision does not transfer to judging another model.** Sol's zero
false positives is a property of what it volunteers when reading freely. Handed
a plausible candidate with a verbatim quote attached, it agrees at the same rate
whether the candidate is real or not. Extraction and adjudication are different
tasks.

**The hard residue is hard by construction.** Stage 3 resolves everything the
readers agree on. What reaches a stage 4 adjudicator is, by definition,
plausible, verbatim and contested. Re-running one of the two readers over the
leftovers of their own disagreement was never likely to add information.

---

## 12.6 The largest loss is silent, and it is one field

Tracing all 179 judge-confirmed obligations through the pipeline:

| Where a true duty ends up | Duties | |
|---|---:|---:|
| Both called it AB, auto-accepted | 65 | 36% |
| One called it AB, review queue | 45 | 25% |
| **Both quoted it, neither called it AB** | **48** | **27%** |
| Neither model quoted it | 21 | 12% |

**39% of real obligations were being lost with no flag at all**, and most of
those were seen and quoted by both models before being classified away by both.
They never entered the queue, so no amount of reviewing the queue recovers them.

The cause is a single field. Of the rejection reasons on that population, 65 of
86 are `is_new_here=false`. Flipping that one boolean alone requalifies 24 of
34. No other field comes close.

This is not a prompt problem. The prompt already argues the point at length and
says "'It is an amending act' is NOT by itself a reason to set
is_new_here=false". That text was committed on 2026-08-12 and the sweep ran on
2026-08-13, so every model read it and got it wrong anyway.

### What shipped

`ab_blocked_only_by_inheritance()` in `ab_extractor/main.py`. It flags any
obligation where `is_new_here=false` is the only thing keeping it out of the
count, qualifying on every other field.

- `scm_verdict` gains `n_inherited_near_miss` and a review reason naming the field
- `obligations_table` gains an `inherited_near_miss` column, so the rows can be
  filtered and not merely counted
- **No verdict changes.** This makes a population visible, it does not overrule
  anything

Across the sweep this flags **82 obligations for Sol over 34 acts** and 79 for
Kimi over 38. Sol's review rate rises from 8% to 29% of acts. That is a real
cost and it is the honest one: those obligations were previously dropped without
trace, and this is the population a false negative hides in.

---

## 12.7 Tools

Both readers get the same five. Four are retrieval. The fifth is the one that
fits this project's architecture rather than fighting it.

| Tool | Purpose |
|---|---|
| `verify_quote(q)` | Runs the exact validator check and returns the hit or the nearest near-miss. Turns quote rejection from a silent post-hoc loss into an in-loop correction. Muse Spark lost 26% of its obligations at this gate and Mistral 15%. |
| `search_act(pattern)` | Regex over the act. Recall in Dutch and French legal text runs through modal markers such as `moet`, `dient`, `is verplicht`, `binnen ... dagen`. |
| `get_provision(ref)` | Re-read one article verbatim rather than trusting what is still in context. |
| `taxonomy_lookup(id)` | Ground the 19 IO types and 47 administrative actions in their definitions rather than in recall. |
| `scm_dry_run(fields)` | Runs the real `obligation_is_ab` and returns the verdict **and the rejection reasons**. The model corrects the field. Python still owns the verdict. |

**One caution.** Section 12.4 showed a model producing 151 perfectly verbatim
quotes for mostly non-obligations. `verify_quote` catches fabricated quotes and
nothing else. A model can quote flawlessly and still be wrong about what the
sentence is. Tools do not rescue a bad framing.

**A second caution.** Every cost figure here assumes single-shot calls. Qwen 3.8
Max already exhausted a 32,000-token budget with no tools at all and returned
nothing on four acts. Tool round-trips multiply reasoning tokens, so adopting
tools means re-measuring cost, not extrapolating it.

---

## 12.8 This is a workflow, not an agent system

Using LangGraph's own distinction: agents "define their own processes and tool
usage" for problems where the solution is not predetermined. Nothing here is
like that. The control flow is fixed and no model ever chooses the next step.

That is a property to defend, not a stage to grow out of. It is what makes the
pipeline reproducible at `seed=7` and auditable line by line. If a future design
proposes a node that decides its own next step, that is a change in kind and
should be argued for explicitly.

LangGraph was considered and is not adopted for orchestration. Checkpointing,
parallel execution and human-in-the-loop are its headline features, and this
pipeline already has all three in forms better suited to the job. The JSONL
ledgers are the audit artifact as well as the resume mechanism, which a
checkpointer does not give you. Reviewers work in batches days later, which an
interrupt model does not fit. If the tool loop in 12.7 is built, that is the one
place where a framework would earn its keep, and it should be revisited then.

---

## 12.9 Open, and honest about it

**The 45-act truth set is the binding constraint on everything above.** The
model ranking, the value of the cascade, and all five experiments rest on it.
The anchoring test also exposed that it does not cover obligations only Kimi
found, because the judge's pool was built from Opus 4.8, Mistral and Opus 5
only. Extending it is worth more than any further architecture work.

**The targeted `is_new_here` audit is promising and unproven.** Asking Sol one
closed question about one field, with a verbatim evidence requirement, corrected
40% of its own errors while leaving 83% of its correct calls alone. That is the
first framing in this sequence to show any discrimination at all, and the
evidence quotes held up: 31 of 33 verbatim, none fabricated, and it declined to
answer twice rather than guess. But Fisher exact gives **p = 0.24** at n = 33,
which is consistent with chance.

Until it is tested at a size where significance is reachable, use it to **rank
the review queue** rather than to apply corrections. Items the audit calls
"created" are 67% precise against a 45% base rate. That helps a reviewer, it
changes no verdict, and the worst case if the effect is noise is a queue ordered
no better than random.

**Not yet measured:** latency and rate limits at 1,000 acts, and the cost of the
tool loop.

---

## 12.10 Reproducing the experiments

| Script | What it answers |
|---|---|
| `run_model_sweep.py` | Eight models over one fixed 150-act set |
| `grade_models.py` | Workbooks and grades against the judge |
| `probe_usage.py` | Real reasoning-token usage and cost per model |
| `sol_adjudicator_test.py` | Can one model rule on another's additions |
| `anchoring_test.py` | Does showing a model the first reader's list suppress recall |
| `is_new_here_audit.py` | Can a focused re-ask fix one field |

Each writes an append-only ledger to `model_eval/data/` and resumes where it
stopped, so none of them costs twice. The last three accept `--score` to
regenerate their tables without spending anything.
