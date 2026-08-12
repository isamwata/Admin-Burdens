# 2. Pipeline architecture

## 2.1 The four stages

```mermaid
flowchart TD
    DB[("Postgres <br/>law_chunks")]

    subgraph S1["STAGE 1 — Corpus export"]
        E["export_to_excel.py <br/><i>stratified, deterministic, read-only</i>"]
    end

    subgraph S2["STAGE 2 — Cleaning"]
        C["StaatsbladCleaner <br/><i>normalise, route by language, <br/>split zones, triage, gate</i>"]
    end

    subgraph S3["STAGE 3 — Extraction  (probabilistic)"]
        L["ObligationExtractor <br/><i>LLM returns FACTS only</i>"]
        V["validate() <br/><i>verbatim-quote check, <br/>vocabulary coercion, <br/>contradiction detection</i>"]
        L --> V
    end

    subgraph S4["STAGE 4 — Judgement  (deterministic)"]
        R["obligation_is_ab() <br/><i>SCM 2004 Figure 1</i>"]
        W["scm_verdict() <br/><i>document-level roll-up <br/>+ review flags</i>"]
        R --> W
    end

    OUT["ab_analysis.xlsx <br/><i>documents · obligations · <br/>needs_review · references</i>"]

    DB --> E
    E -->|"law_chunks_temporal.parquet <br/>396 acts"| C
    C -->|"cleaned_*.parquet <br/>+ llm_text, disposition"| L
    V -->|"extraction_ledger.jsonl <br/>append-only, resumable"| R
    W --> OUT

    style S3 fill:#3a2f4a,stroke:#6b5a85,color:#ffffff
    style S4 fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style OUT fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

| Stage | Module | Input | Output | Deterministic? |
|---|---|---|---|---|
| 1 | `data_extraction_from_db/export_to_excel.py` | Postgres `law_chunks` | `law_chunks_temporal.parquet` | ✅ yes — hash-ordered sampling |
| 2 | `data_cleaning/.../staatsblad_cleaning/main.py` | raw parquet | `cleaned_law_chunks_temporal.parquet` | ✅ yes — pure regex/rules |
| 3 | `ab_extractor/main.py` → `ObligationExtractor` | cleaned parquet | `extraction_ledger*.jsonl` | ❌ **no — this is the only model call** |
| 4 | `ab_extractor/main.py` → `scm_verdict` | ledger | `ab_analysis.xlsx` | ✅ yes — pure Python rules |

Supporting: `ab_taxonomy/main.py` loads `Taxonomie_Synthese_EN.xlsx` and supplies the
controlled vocabularies (19 IO types, 47 administrative actions, 28 cost categories)
to both the prompt and the validator.

---

## 2.2 The central design decision

> The model extracts **facts** about obligations. It never returns a verdict.
> The AB decision is made in Python by `scm_verdict`, applying the Standard Cost
> Model decision tree to those facts.
>
> — module docstring, `ab_extractor/main.py`

### Why

A pilot review of an earlier, end-to-end classification approach found it fully
correct on **5 of 18 documents**. Critically, the errors were concentrated not in the
*reading* step but in the *combination* step. The docstring records the canonical
example: on a Walloon sanitation decree, the model correctly identified the duties in
the text — and then failed to apply the rule that duties on public bodies acting in
an official capacity are not administrative burdens.

That failure mode has a clean fix. Reading legal Dutch, French and German and finding
who owes what to whom is a language task, and a language model is the right tool.
Applying "public body ⇒ not AB" is a lookup, and a language model is the wrong tool
for it — not because it cannot, but because it does so *inconsistently and
unauditably*.

```mermaid
flowchart LR
    subgraph BEFORE["Rejected approach"]
        direction TB
        D1["Document"] --> M1["LLM"] --> VD1["Verdict: AB yes/no"]
        VD1 --> P1["Why? 'The model said so.' <br/>Not reproducible. <br/>Not fixable without retraining."]
    end

    subgraph AFTER["Implemented approach"]
        direction TB
        D2["Document"] --> M2["LLM"] --> F2["Facts: <br/>duty_bearer_kind, cost_category, <br/>recipient_kind, is_new_here, quote"]
        F2 --> RE["Python rule engine"] --> VD2["Verdict + explicit reason <br/>+ verbatim source quote"]
        VD2 --> P2["Why? Named rule, cited article. <br/>Reproducible. <br/>Fixable by editing 10 lines."]
    end

    style AFTER fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style BEFORE fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
```

### What it buys

1. **Auditability.** Every verdict names the rule that produced it and quotes the
   sentence it came from. A reviewer can disagree with a specific step.
2. **Reproducibility.** Re-running `scm_verdict` on a stored ledger gives byte-identical
   output. The expensive, non-deterministic part runs once; the judgement can be
   re-run for free.
3. **Cheap policy changes.** Deciding that `semi_public` bodies should count, or that
   only business burdens should be reported, is a one-line change re-applied to the
   existing ledger. No re-extraction, no API spend.
4. **Isolated error surface.** When a verdict is wrong, it is wrong because a *fact*
   is wrong or a *rule* is wrong, and the two are distinguishable by inspection.

> Extraction is probabilistic. The euro figures that follow are not. Keep the
> boundary sharp.

---

## 2.3 Data contract between stages

```mermaid
flowchart TD
    subgraph ST1["Stage 1 output — one row per act"]
        A1["numac · pub_date_iso · url · doc_type · title <br/>long_text · word_count · prediction · certainty <br/>stratum · pub_year"]
    end

    subgraph ST2["Stage 2 output — one row per act"]
        A2["numac · act_date · pub_date_iso · url · title · doc_type <br/><b>lang · entity · level · act_form</b> <br/><b>n_articles · zone_rule · disposition</b> <br/><b>llm_text</b> · preamble · enacting · annex · raw_text"]
    end

    subgraph ST3["Stage 3 output — one JSONL line per act"]
        A3["numac · model · text_chars · text_truncated <br/>act_relation · amended_acts <br/><b>obligations[]</b> <br/>problems · n_obligations_returned · n_obligations_kept <br/>n_quotes_rejected · quote_reject_rate <br/>n_fields_coerced · n_contradictions · error"]
    end

    subgraph OB["One obligation record"]
        A4["provision · <b>quote</b> · duty_bearer · <b>duty_bearer_kind</b> <br/>recipient · <b>recipient_kind</b> · action · <b>io_id</b> <br/><b>cost_category</b> · admin_actions · reason <br/>data_items · trigger · frequency <br/><b>keep_available</b> · <b>is_new_here</b> · note"]
    end

    subgraph ST4["Stage 4 output — one row per act"]
        A5["numac · <b>ab · ab_business · ab_citizen · ab_scope</b> <br/>n_obligations · n_ab_obligations <br/>n_ab_business · n_ab_citizen · n_semi_public_pending <br/>io_ids · act_relation · reason <br/><b>needs_review · review_reason</b>"]
    end

    ST1 --> ST2 --> ST3
    ST3 -.-> OB
    ST3 --> ST4

    style OB fill:#3a2f4a,stroke:#6b5a85,color:#ffffff
    style ST4 fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
```

**`numac` is the primary key throughout** and is kept as a *string* end to end. It is
an identifier, not a quantity: leading zeros are meaningful, and Excel renders
`2024206098` as `2,024,206,098` if given the chance.

---

## 2.4 Cross-cutting principles

These recur in every module and explain many otherwise-odd lines of code.

### Parquet is the source of truth; Excel is a lossy convenience copy

Every stage writes both. Excel is written because reviewers work in Excel, and it
silently corrupts data in two specific ways:

- **Cell truncation at 32,767 characters.** `llm_text` and `raw_text` routinely exceed
  this. Both writers detect and *report* the truncation instead of letting openpyxl do
  it silently.
- **Dates.** An `.xlsx` round-trip turns a date into a serial number. The cleaner
  documents a real incident: an earlier export wrote every `act_date` as
  `1970-01-01 00:00:25.569` — the Unix epoch plus 25,569 *milliseconds*, where 25,569
  is the day offset between the Excel epoch (1899-12-30) and the Unix epoch. The
  writer had emitted the epoch-offset constant in place of each date and then read it
  back on the wrong time unit. **The parquet was correct throughout.**

`StaatsbladCleaner.load()` therefore prefers a `.parquet` sibling automatically when
handed an `.xlsx` path, and warns when it cannot find one. `parse_pub_date()` repairs
Excel serial numbers by converting any value in the range 20,000–60,000 (≈1954–2064,
which brackets the corpus) from the Excel epoch.

### Nothing is silently dropped

Every point where data could be lost is counted and surfaced:

| Loss point | Made visible as |
|---|---|
| Obligation fails the verbatim-quote check | `n_quotes_rejected`, `quote_reject_rate` |
| Field coerced to a fallback vocabulary value | `n_fields_coerced` |
| Classification fields contradict each other | `n_contradictions`, `quality_flags` |
| Document text cut before extraction | `text_truncated` |
| Cleaner could not parse the document | `disposition = gated_unknown` |
| Extraction failed entirely | `error`, `ab = None` (never `False`) |

The reasoning is stated in the code: a dropped obligation makes a document look like
it has none, which is *indistinguishable from a document that genuinely has none*,
and that biases the measured AB rate downward.

### Failure is never a negative result

A document whose extraction failed gets `ab = None`, not `ab = False`. A document with
no extraction record at all gets `ab = NA` and `review_reason = "no extraction record
for this document"`. "We don't know" and "no" are different answers and are stored
differently.

### Advisory signals never decide substance

The cleaner's `disposition` is an opinion about *parse quality*, not about whether an
act creates an obligation. An earlier version gated extraction on it, which meant a
regex weakness silently decided the substantive outcome for about a quarter of the
corpus. Now **every document is sent to the model**, and `disposition` travels through
to the output as a review flag only.

### Repo-anchored paths

Ledger and workbook paths resolve against the repo layout (`Path(__file__).parent`),
never the working directory. A ledger written to a random `cwd` silently re-extracts
the whole corpus on the next run — at full API cost.

---

## 2.5 Relationship to the wider repository

`model_eval/` is a **research and evaluation track**, deliberately separate from the
production service at the repo root.

```mermaid
flowchart LR
    subgraph PROD["Production service — repo root"]
        SC["backend/scraper.py <br/><i>scrapes ejustice.just.fgov.be</i>"]
        PR["backend/predictor.py <br/><i>legacy Keras/LSTM classifier</i> <br/><i>model/classifier/*.pickle</i>"]
        LS["backend/law_store.py <br/><i>chunks + embeddings</i>"]
        API["backend/main.py <br/><i>FastAPI</i>"]
        SC --> PR --> LS --> API
    end

    DB[("Postgres <br/>law_chunks")]
    LS --> DB

    subgraph EVAL["model_eval — this documentation"]
        EX["export"] --> CL["clean"] --> LLM["LLM extract"] --> RULE["SCM rules"]
    end

    DB --> EX

    style EVAL fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
```

The legacy classifier (`prediction`, `certainty` columns) is the thing being replaced.
`model_eval` reads its output columns because they are in the table, and — as
[chapter 3](03-corpus-export.md) explains — the export currently *filters on them*,
which is a live methodological issue rather than an intended design.

---

**Next:** [3. Corpus export →](03-corpus-export.md)
