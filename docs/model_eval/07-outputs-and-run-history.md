# 7. Outputs and run history

---

## 7.1 The reviewer workbook

`write_analysis_workbook()` produces `ab_analysis.xlsx` with five sheets.

```mermaid
flowchart TD
    W["ab_analysis.xlsx"]
    S1["<b>documents</b> — 246 rows <br/><i>one per act: the verdict, <br/>the counts, the flags</i>"]
    S2["<b>obligations</b> — 1,207 rows <br/><i>one per obligation: <br/>the citable evidence</i>"]
    S3["<b>needs_review</b> — 80 rows <br/><i>the questionable documents, <br/>pre-filtered</i>"]
    S4["<b>io_reference</b> — 19 rows <br/><i>IO type definitions</i>"]
    S5["<b>action_reference</b> — 47 rows <br/><i>administrative actions</i>"]

    W --> S1 & S2 & S3 & S4 & S5

    style S2 fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style S3 fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

The `needs_review` sheet exists because *"a reviewer opening this workbook should land
on the questionable rows first, not have to filter for them."*

### Sheet `documents`

| Group | Columns |
|---|---|
| Identity | `numac`, `act_date`, `pub_date_iso`, `title`, `doc_type`, `act_form`, `entity`, `level`, `lang`, `url` |
| Structure | `n_articles`, `disposition`, `act_relation` |
| **Verdict** | `ab`, `ab_business`, `ab_citizen`, `ab_scope`, `n_obligations`, `n_ab_obligations`, `n_ab_business`, `n_ab_citizen`, `n_semi_public_pending`, `io_ids`, `reason` |
| **Extraction quality** | `needs_review`, `review_reason`, `n_obligations_returned`, `n_quotes_rejected`, `quote_reject_rate`, `n_fields_coerced`, `n_contradictions`, `text_chars`, `text_truncated` |

Roughly a third of the columns describe **how much to trust the other two thirds**.
That ratio is intentional.

### Sheet `obligations` — the audit surface

The important columns, in the order a reviewer uses them:

| Purpose | Columns |
|---|---|
| Locate it | `numac`, `title`, `url`, **`provision`** |
| Verify it | **`quote`** — verbatim from the source |
| Understand the classification | `io_id`, `io_name`, `io_cluster`, `cost_category`, `cost_category_name` |
| Check the SCM facts | `duty_bearer`, `duty_bearer_kind`, `recipient`, `recipient_kind`, `action`, `data_items`, `trigger`, `frequency`, `keep_available`, `is_new_here` |
| See the P-side | `admin_actions`, `admin_action_names`, `std_minutes_known`, `std_minutes_missing` |
| Check the verdict | **`counts_as_ab`**, `ab_scope`, **`model_reason`**, **`rule_reason`**, `contradiction` |

The review workflow this supports:

```mermaid
flowchart LR
    A["Read the <b>quote</b>"] --> B{"Does it say <br/>what the row claims?"}
    B -- no --> C["<b>Extraction error.</b> <br/>Fix the prompt."]
    B -- yes --> D["Read <b>model_reason</b>"]
    D --> E{"Is the classification <br/>right?"}
    E -- no --> F["<b>Classification error.</b> <br/>Fix the prompt rule."]
    E -- yes --> G["Read <b>rule_reason</b>"]
    G --> H{"Does the SCM tree <br/>reach the right verdict?"}
    H -- no --> I["<b>Rule error.</b> <br/>Fix obligation_is_ab(). <br/>Re-run stage 4 free."]
    H -- yes --> J["✅ Verified"]

    style J fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style C fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style F fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style I fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

Note the asymmetry in cost. Errors localised to the **rule** are fixed and re-applied
to the stored ledger for free. Errors localised to **extraction** require an API re-run.
This is the practical payoff of the facts/verdict split described in
[chapter 2](02-pipeline-architecture.md).

### Excel handling

Two things are forced, both because Excel silently corrupts them otherwise:

- **Date formats.** `datetime_format="YYYY-MM-DD"` on the writer, *and* the number
  format stamped directly onto every `act_date` and `pub_date_iso` cell — the writer
  setting is not always honoured, and the default carries a `00:00:00` tail.
- **List columns.** Any column containing Python lists (`io_ids`, `amended_acts`) is
  joined with `"; "` before writing.

---

## 7.2 Run history

Every run is preserved. The file naming records what each one was.

```mermaid
timeline
    title Extraction runs
    Smoke test : 6 docs : 0 obligations : plumbing check
    E2E prompt A/B : 9 docs x2 : old prompt 46 kept, 8 rejected : new prompt 50 kept, 4 rejected
    Scale test : 50 docs : 233 obligations : 58 contradictions surfaced
    pre_scm_fixes : 246 docs : 1,088 obligations : 134 contradictions, 100 AB docs
    run1 : 246 docs : 1,171 obligations : 4 contradictions, 110 AB docs
    Opus attempt : 246 docs : 230 errors : 226 were Insufficient credits : abandoned
    mistral_run2 : 246 docs : 1,207 obligations : 2 contradictions, 113 AB docs : CURRENT
```

### Full comparison

| Ledger | Docs | Model | Errors | Returned | Kept | Quote-rejected | Contradictions |
|---|---|---|---|---|---|---|---|
| `test_smoke_6docs` | 6 | mistral-medium-3-5 | 0 | 0 | 0 | 0 | 0 |
| `test_e2e_9docs_old_prompt` | 9 | mistral-medium-3-5 | 0 | 54 | 46 | 8 (14.8%) | 0 |
| `test_e2e_9docs_new_prompt` | 9 | mistral-medium-3-5 | 0 | 54 | 50 | **4 (7.4%)** | 0 |
| `test_run_50docs` | 50 | mistral-medium-3-5 | 0 | 257 | 233 | 24 (9.3%) | 58 |
| `extraction_ledger_pre_scm_fixes` | 246 | mistral-medium-3-5 | 0 | 1,222 | 1,088 | 134 (11.0%) | **134** |
| `extraction_ledger_run1` | 246 | mistral-medium-3-5 | 0 | 1,340 | 1,171 | 169 (12.6%) | 4 |
| `extraction_ledger_opus_partial` | 246 | **claude-opus-5** | **230** | 85 | 85 | 0 | 0 |
| **`extraction_ledger_mistral_run2`** | **246** | **mistral-medium-3-5** | **0** | **1,376** | **1,207** | **169 (12.3%)** | **2** |

### What each stage established

**Smoke test, 6 documents, 0 obligations.** Zero is a legitimate answer — many acts
create no information obligation — so this tested the plumbing (auth, schema
enforcement, ledger writes), not the classification.

**Prompt A/B, 9 documents, two ledgers.** The clean controlled comparison in the
project: identical documents, identical model, different prompt. The revised prompt cut
the quote-rejection rate from **14.8% to 7.4%** and kept 50 obligations instead of 46.
The verbatim-quote rule earned its place here.

**50-document scale test.** Surfaced **58 contradictions** — the signal that
`cost_category` and `duty_bearer_kind` were being chosen independently and
inconsistently. This is what motivated the explicit ordering rule in the prompt
(*"decide `duty_bearer_kind` FIRST, `cost_category` SECOND"*) and the automated
contradiction check in `validate()`.

**`pre_scm_fixes` → `run1`: the decisive change.** 134 contradictions fell to 4.

```mermaid
xychart-beta
    title "Contradictory classifications per 1,000 obligations"
    x-axis ["50-doc test", "pre_scm_fixes", "run1", "mistral_run2"]
    y-axis "contradictions per 1,000" 0 --> 260
    bar [249, 123, 3, 2]
```

Alongside it, the AB counts moved because the prompt stopped mislabelling public-body
duties as 1.1:

| | pre_scm_fixes | run1 | mistral_run2 |
|---|---|---|---|
| Obligations kept | 1,088 | 1,171 | **1,207** |
| Qualifying as AB | 384 | 509 | **550** |
| Documents with AB | 100 | 110 | **113** |
| — business | 84 | 100 | **102** |
| — citizen | 21 | 19 | **20** |
| Contradictions | 134 | 4 | **2** |
| Documents needing review | 68 | 29 | **24** |
| Docs with pending semi-public | 25 | 13 | **12** |

Note that AB counts went **up**, not down, as the rules got stricter. The pre-fix run
was losing genuine obligations to contradictions and review flags; tightening the
prompt recovered them while removing the false positives.

**The Opus attempt — a billing failure, not a model failure.** 230 of 246 documents
errored, but **226 of those errors are `Insufficient credits`** from OpenRouter: the
account ran dry mid-run. The 16 documents that completed produced 85 obligations, all
passing the quote check. The outputs were fine; the funding was not. The workbook is
retained as `ab_analysis_OPUS_FAILED_DO_NOT_USE.xlsx`, with 246 rows in `needs_review`
because almost every one carries `error`. Full breakdown in
[chapter 5 §5.8](05-llm-extraction.md#58-model-comparison).

---

## 7.3 Which file is which

### Ledgers — `model_eval/data/*.jsonl`

| File | Keep? | Why |
|---|---|---|
| `extraction_ledger_mistral_run2.jsonl` | ✅ **current** | the production run |
| `extraction_ledger_run1.jsonl` | ✅ | previous run, for comparison |
| `extraction_ledger_pre_scm_fixes.jsonl` | ✅ | the before-picture of the prompt fix |
| `extraction_ledger_opus_partial.jsonl` | ⚠️ | 226/230 errors are Insufficient credits — evidence of the billing failure |
| `test_*_ledger*.jsonl` | ✅ | the A/B evidence; small |

### Workbooks — `model_eval/data/*.xlsx`

| File | Status |
|---|---|
| `ab_analysis_for_review.xlsx` | **the deliverable** — the newest build |
| `ab_analysis_mistral_run2.xlsx` | same extraction, **older entity classification** |
| `ab_analysis_run1.xlsx` | previous run |
| `ab_analysis_pre_scm_fixes.xlsx` | before the prompt fix |
| `ab_analysis_OPUS_FAILED_DO_NOT_USE.xlsx` | ⛔ named to prevent accidental use |
| `data/generated_analysis/test_*.xlsx` | test-run outputs |

> **`for_review` and `mistral_run2` are the same extraction, rebuilt at different
> times.** Their `documents` sheets are identical in every column *except* `entity` and
> `level`: `mistral_run2` has **30 of 246 acts as `Unknown`**, `for_review` has **1**.
> The difference is the cleaner's entity classifier — the promulgation-formula source
> and the parliament-form patterns described in
> [chapter 4 §4.12](04-text-cleaning.md#412-metadata-extraction) — not the extraction or
> the verdicts. `for_review` is the newer build. This is also a demonstration of the
> architecture working as intended: an improvement to stage 2 was propagated into a
> finished workbook by re-running stages 2 and 4 against the stored ledger, with no
> API calls.

### Corpora — `model_eval/data/`

| File | Contents |
|---|---|
| `law_chunks_temporal.parquet` | **source of truth** — 396 acts as exported |
| `law_chunks_temporal.xlsx` | lossy copy |
| `cleaned_law_chunks_temporal.parquet` | **source of truth** — 396 acts, cleaned |
| `cleaned_law_chunks_temporal.xlsx` | lossy copy |
| `taxonomy_definitions/Taxonomie_Synthese_EN.xlsx` | the taxonomy; drives prompt and validator |

---

## 7.4 Headline results

From `extraction_ledger_mistral_run2` — **246 acts published in 2025 and 2026**.

```mermaid
flowchart LR
    A["396 acts exported"] --> B["246 extracted <br/><i>2025–2026</i>"]
    A --> C["150 not yet extracted <br/><i>1999 / 2005 / 2010</i>"]
    B --> D["1,376 obligations returned"]
    D --> E["1,207 kept <br/><i>169 failed the quote check</i>"]
    E --> F["<b>550 qualify as AB</b> <br/>518 business · 32 citizen"]
    F --> G["<b>113 of 246 acts <br/>impose AB</b> (46%)"]

    style C fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style G fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

| Measure | Value |
|---|---|
| Acts assessed | 246 |
| **Acts imposing administrative burden** | **113 (46%)** |
| — on businesses | 102 (41%) |
| — on citizens | 20 (8%) |
| Obligations validated | 1,207 |
| **Obligations qualifying as AB** | **550 (46%)** |
| Acts flagged for human review | 80 |
| Acts with unresolved semi-public bearers | 12 |
| Extraction failures | 0 |

### Reading these numbers correctly

1. **They cover 2025–2026 only.** The three historical strata exist in the corpus but
   have not been extracted. **No temporal comparison has been performed yet** — that was
   the purpose of the stratified sample, and it is the obvious next run.
2. **They are conditional on the legacy classifier.** Every act in the corpus was
   pre-selected by the model this pipeline is meant to replace. 46% is not the rate over
   all Belgian legislation. See [chapter 3 §3.5](03-corpus-export.md#35--the-corpus-is-conditional-on-the-legacy-classifier).
3. **26% of the corpus is truncated upstream.** See
   [chapter 8 §8.1](08-limitations-and-next-steps.md).
4. **They are counts, not euros.** P × Q is not computed. An act imposing one annual
   notification and an act imposing twelve monthly reports on every employer in Belgium
   both count as "1 act with AB".
5. **80 documents are flagged.** The results are a reviewable draft, not a finished
   measurement.

---

**Next:** [8. Limitations and next steps →](08-limitations-and-next-steps.md)
