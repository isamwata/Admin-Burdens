# 11. The model sweep: workbooks and grades

`run_model_sweep.py` ran eight models over one fixed set of **150 acts** with one
unchanged prompt. `grade_models.py` turns those ledgers into reviewer workbooks and
scores the models against each other.

```
python -u grade_models.py                 # workbooks + the full report
python -u grade_models.py --no-workbooks   # grades only
```

Nothing in this step calls a model. It reads ledgers.

---

## 11.1 The document set is not a random sample

The sweep set was built to contain every act already known to break something —
reader disagreement, truncation at 32,767 characters, missing article markers, prior
extraction errors, quote-rejection above 25%, contradictory fields — and only then
filled out deterministically. See `trouble_docs()` in `run_model_sweep.py`.

**Every number below is therefore a hard-case number, not a corpus average.** A model
that scores 62% here is not wrong on 38% of Belgian legislation; it is wrong on 38%
of the cases that were selected for being hard. The ranking transfers; the absolute
levels do not.

---

## 11.2 One workbook per model

`data/model_comparisons/workbooks/ab_analysis_<model>.xlsx`, eight files, produced by
the same `write_analysis_workbook()` the production runs use — same five sheets, same
columns, same `needs_review` pre-filter. See
[10 — Workbook data dictionary](10-workbook-data-dictionary.md); nothing about them
is sweep-specific, so they can be reviewed exactly like a production workbook.

| Model | Documents | Obligations | Flagged for review |
|---|---:|---:|---:|
| fable-5 | 150 | 674 | 56 |
| gpt-5.6-sol | 150 | 671 | 54 |
| grok-4.5 | 150 | 605 | 54 |
| kimi-k3 | 150 | 570 | 54 |
| gpt-5.6-luna | 150 | 536 | 54 |
| qwen3.8-max | 150 | 450 | 55 |
| glm-5.2 | 150 | 408 | 51 |
| muse-spark-1.1 | 150 | 394 | 75 |

---

## 11.3 What is being graded, and against what

Four sections, kept apart because only one of them has a ground truth.

```mermaid
flowchart LR
    L["8 sweep ledgers<br/>+ 3 baselines"]
    A["<b>A. act-level</b><br/><i>vs judge truth<br/>45 acts</i>"]
    B["<b>B. duty recall</b><br/><i>vs judge truth<br/>179 obligations</i>"]
    C["<b>C. quality</b><br/><i>mechanical<br/>150 acts</i>"]
    D["<b>D. consensus</b><br/><i>leave-one-out<br/>150 acts</i>"]
    S["<b>scorecard</b><br/><i>weighted mean</i>"]

    L --> A & B & C & D
    A & B & C --> S

    style A fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style B fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style D fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

**The ground truth.** The extraction judge (`judge_extraction.py`) graded pooled,
anonymised obligations from Opus 4.8, Mistral and Opus 5 on the 45 disputed acts, and
its corrected fields were passed back through the unchanged SCM rule engine. That
gives a per-act reference verdict and a list of the obligations the judge accepted as
AB-qualifying. All 45 of those acts are inside the sweep's 150.

**None of the eight sweep models contributed to that pool**, so for them the 45 acts
are a genuinely held-out test set. The three pooled readers are scored alongside them
for scale and are marked `*` — their numbers are not held out and are not comparable
to the sweep models' on equal terms.

Section D is a leave-one-out majority vote among the readers. It is **not** a truth:
ten models can be wrong together, and on a corpus selected for being difficult they
will be. It measures distance from the pack, nothing more.

---

## 11.4 Scorecard

Weights: act accuracy 40%, duty recall 25%, quote fidelity 20%, field hygiene 15%.
They are a judgement call, are printed with the report, and every component is also
reported raw so a reader can re-weight them.

| # | Model | Score | Grade | Act | Recall | Quote | Fields | Held out |
|---|---|---:|:--|---:|---:|---:|---:|:--|
| 1 | gpt-5.6-sol | 0.838 | B | 76% | 75% | 100% | 100% | yes |
| 2 | kimi-k3 | 0.820 | B | 69% | 78% | 100% | 99% | yes |
| 3 | fable-5 | 0.793 | C | 62% | 78% | 100% | 100% | yes |
| 4 | grok-4.5 | 0.768 | C | 60% | 72% | 100% | 100% | yes |
| 5 | gpt-5.6-luna | 0.745 | C | 62% | 60% | 98% | 100% | yes |
| 6 | glm-5.2 | 0.734 | C | 53% | 69% | 99% | 100% | yes |
| 7 | mistral | 0.714 | C | 49% | 80% | 85% | 99% | no * |
| 8 | opus48 | 0.706 | C | 51% | 61% | 100% | 100% | no * |
| 9 | **qwen3.8-max** | **0.704** | **C** | 62% | 45% | 98% | 97% | yes |
| 10 | muse-spark-1.1 | 0.647 | D | 56% | 51% | 74% | 100% | yes |

Bands: A ≥ 0.90, B ≥ 0.80, C ≥ 0.70, D ≥ 0.60, else F.

---

## 11.5 A — Act-level, against the judge-corrected verdict (45 acts)

| Model | Agree | Of | Rate | False + | False − |
|---|---:|---:|---:|---:|---:|
| opus5 * | 35 | 45 | 78% | 6 | 4 |
| gpt-5.6-sol | 34 | 45 | 76% | **0** | 11 |
| kimi-k3 | 31 | 45 | 69% | 3 | 11 |
| fable-5 | 28 | 45 | 62% | 2 | 15 |
| gpt-5.6-luna | 28 | 45 | 62% | 2 | 15 |
| qwen3.8-max | 28 | 45 | 62% | 5 | 12 |
| grok-4.5 | 27 | 45 | 60% | 6 | 12 |
| muse-spark-1.1 | 25 | 45 | 56% | 5 | 15 |
| glm-5.2 | 24 | 45 | 53% | 4 | 17 |
| opus48 * | 23 | 45 | 51% | 3 | 19 |
| mistral * | 22 | 45 | 49% | **15** | 8 |

`*` contributed to the judge's pool: not a held-out score.

**Every model except Mistral fails in the same direction.** False negatives outnumber
false positives roughly four to one across the board: the acts these models get wrong
are overwhelmingly acts that *do* create an administrative burden and were called
clean. Mistral is the mirror image — 15 false positives against 8 false negatives.
That is a systematic difference in where each model sits on the same trade-off, not a
difference in care, and it means a Mistral-derived AB count and an Opus-derived one
are not off by noise in the same direction.

`gpt-5.6-sol` is the only reader with zero false positives on this set.

---

## 11.6 B — Duty-level recall (179 judge-accepted obligations)

Matched on the normalised quote, containment either way, minimum 30 characters —
two models rarely cut the same sentence at the same point.

| Model | Found | Missed | Recall | AB claimed | Unmatched |
|---|---:|---:|---:|---:|---:|
| opus5 * | 156 | 23 | 87% | 97 | 29 (30%) |
| mistral * | 143 | 36 | 80% | 106 | 67 (63%) |
| kimi-k3 | 140 | 39 | 78% | 61 | 17 (28%) |
| fable-5 | 139 | 40 | 78% | 52 | 14 (27%) |
| gpt-5.6-sol | 134 | 45 | 75% | 64 | 18 (28%) |
| grok-4.5 | 128 | 51 | 72% | 58 | 15 (26%) |
| glm-5.2 | 124 | 55 | 69% | 59 | 16 (27%) |
| opus48 * | 109 | 70 | 61% | 40 | 13 (32%) |
| gpt-5.6-luna | 108 | 71 | 60% | 48 | 16 (33%) |
| muse-spark-1.1 | 91 | 88 | 51% | 47 | 15 (32%) |
| qwen3.8-max | 81 | 98 | **45%** | 53 | 20 (38%) |

**These recall numbers are higher than `judge_report.py`'s and measure a different
thing.** `judge_report.py` credits a reader only when its obligation was in the
judge's pool *with the reader's own field values* — "found it **and** classified it
correctly", which is why Opus 4.8 scores 27% there and 61% here. The sweep models were
never in that pool, so the only question that can be asked of all ten readers on equal
terms is the one asked here: did it quote the sentence at all? Read this table as
detection, and `judge_report.py` section 3 as detection-plus-classification. Neither
supersedes the other, and act-level accuracy in 11.5 reproduces `judge_report.py`
section 4 exactly for the three overlapping readers.

**`unmatched` is indicative only.** The judge looked for misses relative to the three
pooled readers, so a real duty that only a sweep model found lands in this column as
if it were an error. The sweep models cluster tightly at 26–33%, which is roughly the
floor the measurement can produce. Mistral's 63% is far outside that band and is a
real finding rather than an artefact.

---

## 11.7 C — Extraction quality (all 150 acts)

Mechanical; no ground truth needed.

| Model | Err | Returned | Kept | Rejected | Contra | Coerced | Ctrl | Review | AB rate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| fable-5 | 0 | 674 | 674 | 0 (0%) | 2 | 0 | 0 | 11% | 50% |
| gpt-5.6-sol | 0 | 672 | 671 | 1 (0%) | 3 | 0 | 0 | 8% | 49% |
| kimi-k3 | 1 | 571 | 570 | 1 (0%) | 0 | 0 | 0 | 8% | 51% |
| opus48 | 0 | 434 | 433 | 1 (0%) | 1 | 3 | 0 | 5% | 51% |
| grok-4.5 | 0 | 607 | 605 | 2 (0%) | 0 | 0 | 0 | 8% | 53% |
| glm-5.2 | 0 | 412 | 408 | 4 (1%) | 1 | 0 | 0 | 3% | 43% |
| qwen3.8-max | **4** | 459 | 450 | 9 (2%) | 0 | 0 | 0 | 9% | 48% |
| gpt-5.6-luna | 0 | 547 | 536 | 11 (2%) | 2 | 0 | 0 | 5% | 45% |
| mistral | 0 | 1094 | 931 | 163 (15%) | 7 | 0 | 0 | 20% | 66% |
| muse-spark-1.1 | 0 | 532 | 394 | 138 (26%) | 0 | 0 | **334** | 31% | 51% |

Three things worth acting on:

- **Quote fidelity separates the field cleanly.** Seven models lose 0–2% of their
  obligations to the verbatim-quote check. Mistral loses 15% and muse-spark-1.1 loses
  26% — they are paraphrasing the act rather than quoting it, and the paraphrase is
  caught. Every one of those obligations is dropped, which is why muse-spark returns
  532 and keeps 394.
- **`muse-spark-1.1` emits 334 ASCII control characters** inside `reason`,
  `data_items`, `amended_acts`, `trigger`, `duty_bearer`, `recipient` and `provision`.
  No other model emits any. `openpyxl` refuses to write them, so the workbook build
  strips them on a copy and the count is reported here instead — the grades are
  computed from the raw records. Any consumer of that ledger, not just Excel, has to
  handle this.
- **`kimi-k3`'s one hard failure** is a truncated JSON response
  (`Unterminated string ... char 12342`) on a single act.
- **`qwen3.8-max` has the worst completion rate in the sweep, and the failures are
  not random.** All four are documents of 33,000 characters or more: 4 of the 63
  oversized acts failed (6%), and **none of the 87 acts below 33k did**. Two died as
  `empty content (finish_reason=length)` — the model spent its entire 32,000-token
  budget reasoning and emitted nothing at all — and two as JSON truncated mid-string.
  See 11.9.

Volume is not quality. Mistral returns 1,094 obligations — 2.7× Opus 4.8's 434 — and
scores below it on act-level accuracy while producing 15 of the 22 false positives in
section A.

---

## 11.8 D — Agreement with the pack (150 acts)

Leave-one-out: a model's own vote is excluded from the consensus it is measured
against. Counting it makes the outlier column unreachable — an act cannot be
unanimous among all readers *and* disagreed with by one of them — so the naive
version prints zero for everyone regardless of the data.

66 of 150 acts are unanimous.

| Model | With majority | Of | Rate | Alone against all |
|---|---:|---:|---:|---:|
| kimi-k3 | 130 | 149 | 87% | 0 |
| muse-spark-1.1 | 130 | 150 | 87% | 1 |
| gpt-5.6-sol | 124 | 150 | 83% | 1 |
| fable-5 | 124 | 150 | 83% | 0 |
| glm-5.2 | 123 | 150 | 82% | 3 |
| grok-4.5 | 123 | 150 | 82% | 0 |
| qwen3.8-max | 119 | 146 | 82% | 3 |
| opus48 | 122 | 150 | 81% | 2 |
| gpt-5.6-luna | 121 | 150 | 81% | 1 |
| mistral | 104 | 150 | 69% | **14** |

Adding Qwen moved every row slightly — it is a tenth vote in a leave-one-out majority,
so this table is not comparable cell-for-cell with a nine-reader version. The shape is
unchanged: Mistral stands alone against every other reader on 14 acts, no one else
exceeds 3, and unanimity fell from 69 acts to 66 because Qwen breaks three of them.

Qwen's `of` column reads 146, not 150 — the four acts it failed on have no verdict to
compare, and are dropped for Qwen alone rather than counted as agreement.

The pairwise matrix is in the `pairwise_agreement` sheet. Its floor is Mistral against
glm-5.2 at 0.61; every pair not involving Mistral sits between 0.74 and 0.87. Qwen's
closest neighbour is grok-4.5 at 0.82 and its most distant is fable-5 at 0.74.

---

## 11.9 Qwen 3.8 Max, added after the first seven

`qwen/qwen3.8-max` was run separately, on the same 150 documents with the same prompt
and the same `max_tokens=32000`, and graded on the same held-out 45 acts. It finished
in 2h23m across 8 threads.

It ranks **9th of 10** with a score of 0.704, and the two halves of that result
disagree in a way worth reading carefully:

- **Act-level accuracy 62%** — mid-pack, tied exactly with fable-5 and gpt-5.6-luna,
  and ahead of glm-5.2, opus48 and Mistral.
- **Duty-level recall 45%** — last of all ten readers, 6 points below muse-spark-1.1
  and 42 below Opus 5.

Those are consistent, not contradictory. An act is flagged AB the moment **one**
qualifying obligation is found, so a terse reader can call the act right while missing
most of the individual duties inside it. Qwen returned 459 obligations where fable-5
returned 674 from the identical corpus. If the deliverable is an act-level AB
flag, Qwen is ordinary; if it is the obligation register that feeds a P × Q cost
estimate, it is the weakest reader in the sweep, and the act-level number conceals
that.

**The token budget, not the model's reading, caused the four failures.** All four are
acts of 33,000+ characters. Two returned `finish_reason=length` with empty content —
the entire 32,000-token budget went to reasoning with nothing emitted — and two
returned JSON cut mid-string.

**These were not retried at a higher budget, deliberately.** Every other model ran at
the same prompt and the same 32k ceiling, and `run_model_sweep.py` is explicit that
this is what makes *"any difference in the results is the model"* true. Raising the
ceiling for one entrant would improve its score by changing the test. The 32k budget
is the pipeline's real configuration, so failing against it is a real result. Whether
Qwen clears those four acts at a higher ceiling is a separate and legitimate
experiment — it just is not this one, and it would need every model re-run to stay
comparable.

None of the four failures fall inside the disputed 45, so the act-level score in 11.5
is computed over the full 45 acts and is not depressed by them. The consensus table
drops those four for Qwen only.

Cost: the pre-run estimate was $5.93. The ledger does not record token usage, so the
actual figure has to be read off the OpenRouter dashboard — given two calls that burned
a full 32k budget producing nothing, expect it above the estimate.

---

## 11.10 A bug this run exposed

`scm_verdict()` decided a document had failed with `if r.get("error"):` on a row read
back through pandas. Under pandas 3.x, one error string anywhere in the ledger types
the whole `error` column as `str` and fills the empty slots with `NaN` — and
`bool(nan)` is `True`.

`kimi-k3` had exactly one failed act out of 150. All 150 were therefore reported as
`ab=None`, "extraction failed", 0 obligations kept, 100% flagged for review. The model
scored zero on every metric and would have been written off.

The failure mode is silent and only appears in ledgers that contain **at least one**
real error, which is why every run so far had missed it: the production ledgers have
none. The Qwen run added a second ledger it would have destroyed — four errors, so all
150 of its documents would likewise have read as failed, and the model would have
scored zero rather than ninth. Fixed by `record_error()` in `ab_extractor/main.py`, which normalises the NaN
back to `None`; `judge_extraction.pool()` had the same check on a DataFrame row and is
fixed too. Any other DataFrame-row truthiness test on a nullable ledger column is
suspect for the same reason.

---

## 11.11 Outputs

| Path | Contents |
|---|---|
| `model_eval/data/model_comparisons/workbooks/ab_analysis_<model>.xlsx` | Eight reviewer workbooks, standard five-sheet layout |
| `docs/model_eval/comparison_report/model_grades.xlsx` | `scorecard`, `act_level_vs_judge`, `duty_level_vs_judge`, `quality`, `consensus`, `pairwise_agreement`, `per_act_verdicts`, `weights` |
| `docs/model_eval/comparison_report/model_grades.csv` | The scorecard alone |

---

## 11.12 Reading these results

`gpt-5.6-sol` and `kimi-k3` are the two held-out models that clear 0.80, and
`gpt-5.6-sol` leads on the one metric with a real ground truth while being the only
reader with no false positives. Adding Qwen 3.8 Max did not disturb the top of the
table — it entered at 9th.

Three cautions before anything is decided on this:

1. **45 acts is a small test set**, and it is the hardest 45. A 76% and a 69% on 45
   items are about two acts apart; the gap between rank 1 and rank 2 is not resolved
   by this evidence.
2. **The judge is one model** (`openai/gpt-5.5`) held to the readers' evidence
   standard but not itself independently verified. Section A inherits whatever
   systematic view it has.
3. **Cost and latency are not graded here at all.** `run_model_sweep.py --dry-run`
   prices the sweep; that number belongs next to these grades before a production
   model is chosen.

A fourth caution, added by the Qwen run: **act-level accuracy and duty-level recall
can diverge sharply.** Qwen scores mid-pack on the first and last on the second,
because one found obligation is enough to flag an act. Rank the models on whichever of
those two the deliverable actually needs; the composite score blends them 40/25 and
will mislead if only one matters to you.

The one conclusion the data does support without qualification: **the shared failure
direction is false negatives.** Nine of ten readers miss real burdens far more often
than they invent them. If the pipeline's output is going to be wrong, this is how it
will be wrong, and a review process that only spot-checks the acts flagged as AB will
never see it.
