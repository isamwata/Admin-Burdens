# 10. Workbook data dictionary

Every sheet and every column of the analysis workbook — `ab_analysis_for_review.xlsx`
(generic name `ab_analysis.xlsx`), written by `write_analysis_workbook()`.

Counts and fill rates below are from the current deliverable: **246 documents, 1,207
obligations**, extracted with `mistralai/mistral-medium-3-5`.

---

## 10.1 The five sheets

```mermaid
flowchart TD
    D["<b>documents</b> <br/>246 rows × 33 cols <br/><i>one row per act — the verdict</i>"]
    O["<b>obligations</b> <br/>1,207 rows × 34 cols <br/><i>one row per duty — the evidence</i>"]
    R["<b>needs_review</b> <br/>80 rows × 33 cols <br/><i>subset of documents, <br/>pre-filtered</i>"]
    IO["<b>io_reference</b> <br/>19 rows <br/><i>IO type lookup</i>"]
    AA["<b>action_reference</b> <br/>47 rows <br/><i>admin action lookup</i>"]

    D -->|"numac <br/>1 : many"| O
    D -.->|"where needs_review = TRUE"| R
    O -.->|"io_id"| IO
    O -.->|"admin_actions"| AA

    style D fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style O fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style R fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

| Sheet | Grain | Use it to answer |
|---|---|---|
| `documents` | one act | *Does this act impose an administrative burden?* |
| `obligations` | one duty | *Which duty, on whom, in which article — and is that defensible?* |
| `needs_review` | one act | *Which results should I check by hand first?* |
| `io_reference` | one IO type | *What does `IO-13` mean?* |
| `action_reference` | one action | *What does `AH-6.4` mean?* |

`numac` joins `documents` to `obligations`. A document with `n_obligations = 0` has no
rows in `obligations` at all — **65 of 246 acts** are in that position, which is a
legitimate result, not a gap.

---

## 10.2 Sheet `documents` — 246 rows, 33 columns

### Identity

| Column | Type | Meaning |
|---|---|---|
| `numac` | number | The Staatsblad publication identifier. **Primary key.** See the warning in §10.6. |
| `act_date` | date | *Afkondigingsdatum* — the date the act was **signed**, parsed from the front of its own title. |
| `pub_date_iso` | date | The date it **appeared** in the Staatsblad. Days to weeks after `act_date`. The temporal strata are cut on this. |
| `title` | text | Full Staatsblad title, beginning with the signature date. |
| `url` | text | Direct link to the act on ejustice.just.fgov.be. |

### Classification of the act

| Column | Type | Values in this run |
|---|---|---|
| `doc_type` | text | The Staatsblad's own label: `Koninklijk besluit` 95, `Besluit` 58, `Wet` 45, `Decreet` 26, `Ministerieel besluit` 18, … |
| `act_form` | text | Normalised `doc_type`, lowercased with underscores — **plus `cao`**, which `doc_type` cannot express (collective labour agreements are published as annexes to royal decrees). |
| `entity` | text | Issuing authority: `Federal` 154, `Flanders` 58, `Wallonia` 19, `Brussels` 6, `German-speaking Community` 5, `French Community` 2, `GGC (Brussels)` 1, `Unknown` 1. |
| `level` | text | `federal` 154, `region` 83, `community` 7, `commission` 1, `unknown` 1. |
| `lang` | text | Detected language: `nl` 233, `de` 12, `fr` 1. |
| `n_articles` | number | Articles found in the body after structure re-injection. `0` means the cleaner found none. |
| `disposition` | text | The **cleaner's** opinion of parse quality: `to_llm` 158, `gated_unknown` 66, `triaged_no_ab` 22. **Advisory only** — every document was extracted regardless. |
| `act_relation` | text | What this act does: `amends_existing` 170, `creates_new` 54, `approves_plan` 15, `allocates_budget` 6, `translates` 1. |

### The verdict

| Column | Type | Meaning |
|---|---|---|
| `ab` | TRUE/FALSE | **The headline answer.** Does this act impose at least one administrative burden? `True` 113, `False` 133. Blank/NA would mean *not assessed* — never read a blank as "no". |
| `ab_business` | TRUE/FALSE | At least one burden on a **business**. `True` 102. |
| `ab_citizen` | TRUE/FALSE | At least one burden on a **citizen**. `True` 20. Real AB, outside the business reduction programme (SCM 2004 p12, p40). |
| `ab_scope` | text | `business` 93, `citizen` 11, `business+citizen` 9. **Blank when `ab` is FALSE** — 133 blanks. |
| `n_obligations` | number | Obligations that survived validation for this act. Matches its row count in `obligations`. |
| `n_ab_obligations` | number | How many of those qualified as AB. |
| `n_ab_business` | number | …of which fall on businesses. |
| `n_ab_citizen` | number | …of which fall on citizens. |
| `n_semi_public_pending` | number | Obligations on a **semi-public** body, classified 1.1 but **not counted**, because SCM Definition A turns on whether the body covers its own costs and the act does not say. 12 acts have ≥ 1. |
| `io_ids` | text | Semicolon-joined IO types of the *qualifying* obligations, e.g. `IO-01; IO-06; IO-12`. Blank when `ab` is FALSE. |
| `reason` | text | Why this verdict. Three shapes: `"3 qualifying obligation(s) (2 business, 1 citizen); first: Art. 7 on de werkgever"`, or `"no information obligation found"`, or the deduplicated set of rejection reasons. |

### Extraction quality — how much to trust the row above

| Column | Type | Meaning |
|---|---|---|
| `needs_review` | TRUE/FALSE | Flagged for human checking. `True` 80. **Independent of the verdict** — it flags weak evidence, not a suspect answer. |
| `review_reason` | text | Why. Blank for the 166 unflagged rows. Combines verdict-engine triggers with the cleaner's `gated_unknown`. |
| `n_obligations_returned` | number | What the model returned, **before** validation. |
| `n_quotes_rejected` | number | How many were deleted for failing the verbatim-quote check. |
| `quote_reject_rate` | number 0–1 | `n_quotes_rejected / n_obligations_returned`. Shown as a decimal (`0.0909`), not a percentage. |
| `n_fields_coerced` | number | Fields forced to a fallback value because the model returned an unknown code. **0 across this entire run** — the schema is enforced at the API boundary. |
| `n_contradictions` | number | Obligations whose classification fields contradict each other. Non-zero on 1 document. |
| `text_chars` | number | Characters sent to the model. |
| `text_truncated` | TRUE/FALSE | Did **this pipeline** truncate the document? `False` for all 246. **This does not mean the text was complete** — see §10.6. |

---

## 10.3 Sheet `obligations` — 1,207 rows, 34 columns

One row per extracted duty. This is the sheet to read when checking a verdict.

### Where it came from

| Column | Meaning |
|---|---|
| `numac` | Joins to `documents`. |
| `title`, `entity`, `act_form`, `act_date`, `pub_date_iso`, `url` | Copied from the act, so this sheet stands alone. |
| `act_relation` | The parent act's relation. |
| **`provision`** | The article the duty sits in — `Art. 3`, `Art. 6.40`. Should be the **parent article**, not the paragraph; occasionally a `§` appears (see [chapter 9 §9.5](09-prompt-and-worked-example.md#95-what-this-example-shows-about-prompt-quality)). |
| **`quote`** | **The verbatim sentence, in the source language.** Every one has been located character-for-character in the document text. This is the audit anchor — if the quote does not support the row, the row is wrong. |

### Taxonomy classification

| Column | Meaning |
|---|---|
| `io_id` | Information-obligation type, `IO-01`…`IO-17`, `IO-sub`, `IO-oth`. Joins to `io_reference`. |
| `io_name` | Readable name, e.g. `Providing information to third parties`. |
| `io_cluster` | Grouping: `A. To the government`, `B. To third parties`, `C. Available for inspection`, `D. Internal action`, `E. Voluntary application`, `F. Residual category`. |
| `cost_category` | `1.1` 843, `2.2` 310, `1.3` 35, `1.2` 9, `2.3` 6, `3.2` 2, `2.1` 1, `none` 1. **Only 1.1 is administrative burden.** |
| `cost_category_name` | Readable name. Blank on the single `none` row. |

### The SCM facts

| Column | Meaning |
|---|---|
| `duty_bearer` | Who owes it, **in the source language** — `de werkgever`, `de exploitant`. |
| `duty_bearer_kind` | `private_business` 777, `public_body` 302, `private_individual` 71, `semi_public` 56, `unclear` 1. **The field that most often decides the verdict.** |
| `recipient` | Who receives the information, in the source language. |
| `recipient_kind` | `public_authority` 935, `third_party` 156, `none` 116. |
| `action` | Short English verb: notify, submit, register, retain, label, publish, apply, produce_on_request. |
| `data_items` | The specific information required — the SCM **messages**. Semicolon-joined. Blank on 26 rows. |
| `trigger` | What sets the duty off, in the source language. |
| `frequency` | `event_triggered` 471, `per_application` 264, `one_off` 230, `continuous` 121, `annual` 101, `other` 14, `monthly` 4, `quarterly` 2. |
| `keep_available` | TRUE when the duty is to **retain/hold** information rather than actively send it. `True` on 223. SCM 2004 p9 — these are full information obligations despite having no addressee until asked. |
| `is_new_here` | TRUE when **this** act creates the duty. `False` on 369 — inherited from an earlier act. |

### The P-side (cost quantification seed)

| Column | Meaning |
|---|---|
| `admin_actions` | AA codes for the work a normally efficient actor must perform, e.g. `AH-3.1; AH-6.4`. Joins to `action_reference`. Blank on 9 rows. |
| `admin_action_names` | Readable equivalents, e.g. `Filling in forms and tables; Submitting e-form`. |
| `std_minutes_known` | Sum of DAV standard times for those actions. **Populated on only 67 of 1,207 rows (5.6%)** — see §10.6. |
| `std_minutes_missing` | How many of this row's actions have **no** standard time. `3` on 570 rows, `2` on 477, `1` on 132, `0` on only 27. |

### The verdict, per obligation

| Column | Meaning |
|---|---|
| **`counts_as_ab`** | TRUE/FALSE. `True` 550, `False` 657. |
| `ab_scope` | `business` 518, `citizen` 32. **Blank on the 657 non-qualifying rows.** |
| **`model_reason`** | Written by the **LLM** — why it chose this `io_id` and `cost_category`, citing the article. |
| **`rule_reason`** | Written by the **rule engine** — why the SCM tree accepted or rejected it. Lists *every* failing check, not just the first. |
| `contradiction` | Populated only when the classification fields contradict each other — **2 rows**. |

> **`model_reason` vs `rule_reason` is the diagnostic pair.** If `model_reason` is
> wrong, a *fact* is wrong and the prompt needs work. If `model_reason` is right but
> `rule_reason` rejects it anyway, a *rule* is wrong — and that is fixable without
> re-running the model.

---

## 10.4 Sheet `needs_review` — 80 rows

**A pre-filtered copy of `documents` where `needs_review = TRUE`.** Identical 33
columns; no new information. It exists so a reviewer lands on the questionable rows
without having to filter.

Why these 80 were flagged — five independent triggers, and a document can hit several:

| Trigger | Condition |
|---|---|
| High quote-rejection rate | ≥ 34% of returned obligations failed the verbatim check |
| Total rejection | rejections occurred **and** nothing survived — "no obligation" is unproven |
| Truncation | `text_truncated` is TRUE |
| Contradictions | `n_contradictions > 0` |
| Semi-public bearers | `n_semi_public_pending > 0` |
| Cleaner parse quality | `disposition = gated_unknown` — 66 of the 80 |

Composition: `gated_unknown` 66, `to_llm` 14. **38 of the 80 flagged acts were still
judged to impose AB** — the flag is about evidence strength, not about the verdict
being wrong.

---

## 10.5 Reference sheets

### `io_reference` — 19 rows

| Column | Meaning |
|---|---|
| `io_id` | `IO-01` … `IO-17`, `IO-sub`, `IO-oth` |
| `cluster` | Which of the six clusters it belongs to |
| `io_name_short` | e.g. `Notification (giving notice of …)` |
| `description` | Full definition from the taxonomy workbook |

### `action_reference` — 47 rows

| Column | Meaning |
|---|---|
| `aa_id` | `AH-1.1` … `AH-11.5` |
| `phase` | One of 11: Orientation, Data, Completing, Control, Consultation, Submission, Archiving, Payment, Supervision, Travel, Government |
| `action_en` | e.g. `Familiarising with the obligation` |
| `io_link` | Which IO types this action typically serves, e.g. `All IO, in particular IO-14` |
| `target_group` | e.g. `Businesses, Citizens, Government` |

Both are copied straight from `Taxonomie_Synthese_EN.xlsx` so the workbook is
self-contained — a reviewer never needs the taxonomy file open alongside it.

---

## 10.6 Reading the workbook correctly

### Blank does not mean missing

| Column | A blank means |
|---|---|
| `ab_scope` (both sheets) | The obligation/act did **not** qualify as AB. Not missing data. |
| `io_ids` | No qualifying obligations. |
| `review_reason` | Not flagged. |
| `contradiction` | No contradiction found — the normal case. |
| `std_minutes_known` | **None of this row's actions have a standard time.** Not "zero minutes". |
| `ab` (would be blank) | **Not assessed.** Never read as FALSE. Does not occur in this run — all 246 have a verdict. |

### ⚠️ `text_truncated = FALSE` does not mean the text was complete

This column records whether **this pipeline** truncated the document. It never does —
`max_chars` is `None`. It says nothing about damage inflicted upstream.

**67 of these 246 documents (27%) arrived already truncated at exactly 32,767
characters** — the Excel cell limit, imposed before the text ever reached the database.
Those acts show `text_truncated = FALSE` and look entirely normal here. Their NUMACs
are listed in `data/truncated_numacs_246.csv`. See
[chapter 8 §8.1](08-limitations-and-next-steps.md).

For those rows, every count is a **floor**: whatever sat past character 32,767 was
never read.

### ⚠️ `numac` reads back as a number

The pipeline keeps `numac` as a string end to end, but Excel stores it numerically and
`pd.read_excel` returns `int64`. Any leading zero would be lost, and Excel may display
it as `2,024,206,098`. When re-importing:

```python
pd.read_excel("ab_analysis_for_review.xlsx", sheet_name="documents",
              dtype={"numac": str})
```

### ⚠️ `std_minutes_known` is nearly empty by design

Only **17 of the 47** administrative actions carry a DAV standard time, so only 67 of
1,207 obligations get a total. `std_minutes_missing` quantifies the gap per row — `0`
on just 27 rows. **P × Q is not computable from this workbook yet.** See
[chapter 8 §8.5](08-limitations-and-next-steps.md).

### The numbers are conditional

The 246 acts were pre-selected by the legacy classifier (`prediction = 1`,
`certainty ≥ 0.75`), so "46% impose AB" is 46% *of acts already believed to be
burden-bearing*, not of Belgian legislation. See
[chapter 3 §3.5](03-corpus-export.md#35--the-corpus-is-conditional-on-the-legacy-classifier).

---

## 10.7 Recipes

| Question | How |
|---|---|
| Which acts burden businesses? | `documents` → filter `ab_business = TRUE` (102) |
| Which burden citizens? | `documents` → filter `ab_citizen = TRUE` (20) |
| What exactly must a business do under act X? | `obligations` → filter `numac = X` and `counts_as_ab = TRUE`; read `provision`, `quote`, `action`, `frequency` |
| Verify one verdict | `obligations` → read `quote`, then `model_reason`, then `rule_reason`, in that order |
| Which duty types dominate? | `obligations` → filter `counts_as_ab = TRUE`, pivot on `io_name` |
| Which acts need me most? | `needs_review`, sorted by `n_obligations` descending |
| Find the borderline cases | `documents` → filter `n_semi_public_pending > 0` (12 acts) |
| Compare regions | `documents` → pivot `entity` × `ab` |
| Find likely extraction problems | `documents` → sort by `quote_reject_rate` descending |
| Spot the 2.x rejections | `obligations` → filter `rule_reason` contains `public body` (302) |

---

[← Back to index](README.md)
