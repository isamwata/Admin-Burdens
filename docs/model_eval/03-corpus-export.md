# 3. Corpus export

**Module:** `model_eval/data_extraction_from_db/export_to_excel.py`
**Output:** `data/law_chunks_temporal.parquet` (source of truth) and `.xlsx` (copy)
**Access:** read-only — issues `SELECT` statements only

---

## 3.1 What is being sampled and why

The corpus serves two questions at once:

1. **What is the current administrative-burden footprint of Belgian legislation?**
   → needs *complete* coverage of recent years.
2. **Has it changed over time?**
   → needs *comparable* samples from earlier years.

So the export is **stratified**:

| Stratum | Years | Selection | Acts |
|---|---|---|---|
| `2025-full` | 2025 | every qualifying act | **168** |
| `2026-full` | 2026 | every qualifying act | **78** |
| `1999-sample50` | 1999 | 50, deterministically sampled | **50** |
| `2005-sample50` | 2005 | 50, deterministically sampled | **50** |
| `2010-sample50` | 2010 | 50, deterministically sampled | **50** |
| | | **total** | **396** |

Publication dates in the exported corpus span **1999-01-14 → 2026-04-30**.

```mermaid
timeline
    title Temporal strata in law_chunks_temporal.parquet
    1999 : 50 acts sampled
    2005 : 50 acts sampled
    2010 : 50 acts sampled
    2025 : 168 acts — full year
    2026 : 78 acts — to 30 April
```

---

## 3.2 Three design decisions, each with a failure mode it prevents

### (1) Sampling is at document level, not chunk level

`law_chunks` is named for chunks. If a row were a fragment, then "50 rows from 2005"
would be perhaps a dozen acts — and **biased toward long ones**, because a long act
contributes more rows and so is more likely to be hit.

The export therefore selects 50 **`numac`s** per year first, then pulls every row
belonging to them:

```mermaid
flowchart LR
    W["WRONG <br/>sample 50 rows"] --> WB["~12 acts, <br/>biased toward long acts"]
    R["RIGHT <br/>sample 50 numacs, <br/>then fetch their rows"] --> RB["exactly 50 acts, <br/>unbiased by length"]

    style R fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style RB fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style W fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style WB fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
```

The export verifies this after the fact and prints whether the table is actually
chunked. **In the current export it is not** — `rows per act: max = 1`, one row per
act — so the cleaner's reassembly step is a no-op here. The machinery is retained
because the table's schema does not guarantee it stays that way.

### (2) Sampling is deterministic

Acts are ordered by `md5(numac || SEED)` rather than by `random()`:

```sql
row_number() OVER (
    PARTITION BY pub_year
    ORDER BY md5(numac::text || :seed)
) AS rn
```

with `SEED = "ab-scm-2026"`.

The same seed always returns the same acts, so the sample can be reproduced by anyone
with database access. A hash of a stable identifier is uniform with respect to
anything correlated with the act text, so this costs nothing in sample quality.

> **Record the seed in the methods section of any write-up.** Without it the sample is
> not reproducible, which defeats the point of using a hash.

### (3) No filtering on the legacy classifier — *as designed*

The module docstring states design note 2 in full:

> The pilot review found the existing classifier fully correct on 5/18 documents.
> Filtering a temporal sample on that classifier's output would make each stratum
> conditional on a broken model, and any year-on-year comparison would measure
> classifier behaviour rather than legislative change. This pull is unconditional;
> filtering, if wanted, happens downstream where it is visible.

The reasoning is correct and important. **The code does not currently implement it.**
See §3.5 — this is the most consequential open issue in the export stage.

---

## 3.3 How it runs

```mermaid
flowchart TD
    A["1. pick_documents() <br/><i>one row per act, tagged with its stratum</i>"]
    B["2. fetch_chunks() <br/><i>paginated by id, 250 rows per batch, <br/>5 retries with backoff</i>"]
    C["3. merge stratum + pub_year onto the rows"]
    D["4. normalise_dates() <br/><i>force real datetimes, drop timezones</i>"]
    E["5. resolve_certainty() <br/><i>infer what scale the column is on</i>"]
    F["6. write parquet, then xlsx"]
    G["7. report: rows per act, rows per stratum"]

    A --> B --> C --> D --> E --> F --> G

    style F fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

Two details worth knowing:

- **`text` is aliased to `long_text`** in the SQL so the resulting frame drops straight
  into `StaatsbladCleaner`, whose default `text_col` is `long_text`.
- **`numac` is not coerced to `str`** before being passed as a SQL array parameter. If
  `numac` is an integer column, a text array matches nothing and you get a silent
  empty result — the kind of bug that looks like "the database has no data".
- **Embeddings are excluded by default.** Rendered as text they dominate the payload
  and nothing downstream needs them.

---

## 3.4 The `certainty` column and why it is inferred

Nothing in this repository *computes* `certainty` — it is written by an upstream job.
So the export cannot know what scale it is on, and a threshold like `certainty > 0.75`
means completely different things depending on the answer. `resolve_certainty()`
infers the scale from the values themselves:

| Observed range | Inferred scale | Derived probability |
|---|---|---|
| all values in [0, 1] | `probability` | copied as-is |
| all values in [0, 100] | `percentage` | `x / 100` |
| all values ≤ 0 | `log_probability` | `exp(x)` |
| mixed signs, unbounded | `logit` | `1 / (1 + exp(−x))` |
| anything else | `unrecognised` | left as `NaN` |

The raw column is never modified. The inference is written into the data as two new
columns, `certainty_scale` and `certainty_prob`, so the assumption is visible rather
than buried in code.

**In the current export:** `certainty_scale = "probability"`, values ranging
0.76 → 1.00 (mean 0.96). Every one of the 396 rows has `prediction = 1`.

The function also prints a warning worth repeating: if the scale had turned out to be
`log_probability`, then all values would be ≤ 0 and **the filter `certainty > 0.75`
could never have matched a single row** — a filter that silently returns everything or
nothing is worse than no filter.

> The docstring's own instruction stands: *"This is an inference, not a fact. Confirm
> the scale with whoever populated the column before any number derived from it goes
> in the report."*

---

## 3.5 ⚠️ The corpus *is* conditional on the legacy classifier

The docstring says the pull is unconditional. The code applies a filter:

```python
MIN_PREDICTION = 0
MIN_CERTAINTY  = 0.75
```

and both `SELECT_FULL_YEARS` and `SELECT_SAMPLED_YEARS` carry:

```sql
AND prediction > :min_prediction
AND certainty  >= :min_certainty
```

Since `prediction` is binary, `prediction > 0` selects **only rows the legacy
classifier flagged as burden-bearing**. The exported data confirms it: all 396 rows
have `prediction = 1`, and the minimum `certainty` is 0.76.

### What this means for the results

```mermaid
flowchart TD
    ALL["All Staatsblad acts <br/>in the target years"]
    F["Legacy classifier <br/>prediction = 1 AND certainty >= 0.75"]
    CORP["The 396-act corpus"]
    ALL --> F --> CORP

    N1["Acts the classifier called <br/>NOT burden-bearing"]
    ALL --> N1
    N1 --> MISS["<b>Never seen by this pipeline.</b> <br/>Its false negatives are invisible <br/>and uncountable."]

    style MISS fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style CORP fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

Three concrete consequences:

1. **The 46% AB rate is not a population rate.** It is "46% of acts the legacy
   classifier already believed were burden-bearing". The rate over all Staatsblad
   acts is necessarily lower and is not measured.
2. **Recall against the legacy classifier cannot be measured.** Anything it missed is
   absent from the corpus, so the new pipeline can never be shown to catch it.
3. **The year-on-year comparison is exposed to exactly the risk the docstring names.**
   If the classifier behaves differently on 1999 text than on 2025 text — plausible,
   given vocabulary drift and that it was trained on recent data — then a measured
   change over time partly reflects classifier behaviour, not legislative change.

### The fix

Set `MIN_PREDICTION = -1` (or drop the predicate) and `MIN_CERTAINTY = 0.0`, re-export,
and re-run. The filter columns still travel through to the output, so a
classifier-conditional view can still be produced downstream — *visibly*, which is what
the docstring asked for.

Until then, every figure produced by this pipeline should be reported as **conditional
on the legacy classifier**. This is tracked in
[chapter 8](08-limitations-and-next-steps.md).

---

## 3.6 One more flag: `FETCH_ALL_CHUNKS_OF_MATCHED_DOCS`

Currently `False`, meaning the fetch applies the same `prediction`/`certainty`
predicate to individual rows, not just to document selection.

If the table ever *is* chunked, this setting means a document's other chunks fall
below the threshold and are excluded — leaving the cleaner a **partial act** to parse:
article numbering restarts, the enacting formula may be missing, and the document can
end mid-preamble with its operative provisions in an excluded sibling row. Set it to
`True` in that case.

With the current one-row-per-act table it makes no difference.

---

## 3.7 Output columns

| Column | Source | Used downstream for |
|---|---|---|
| `id` | table PK | pagination and chunk ordering |
| `numac` | table | **primary key everywhere** |
| `pub_date_iso` | table | temporal strata; publication date |
| `url` | table | link back to the source act in the reviewer workbook |
| `doc_type` | table | act form; federal-level fallback in entity classification |
| `title` | table | triage rules, entity classification, `act_date` parsing |
| `long_text` | `text AS long_text` | **the document body** |
| `word_count` | table | — |
| `prediction`, `certainty` | legacy classifier | the filter discussed in §3.5 |
| `stratum`, `pub_year` | added here | grouping for temporal comparison |
| `certainty_scale`, `certainty_prob` | derived | making the scale inference visible |

---

**Next:** [4. Text cleaning →](04-text-cleaning.md)
