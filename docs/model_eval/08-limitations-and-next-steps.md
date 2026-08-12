# 8. Limitations and next steps

Ranked by how much each affects the numbers. Nothing here is hidden in the code — most
of it is flagged in the source itself — but it needs to be in one place before any
figure from this pipeline is published.

---

## 8.1 🔴 26% of the corpus is truncated at 32,767 characters

**102 of 396 documents** have a `long_text` of *exactly* 32,767 characters. None exceed
it.

```mermaid
xychart-beta
    title "Documents truncated at exactly 32,767 characters, by stratum"
    x-axis ["1999", "2005", "2010", "2025", "2026"]
    y-axis "documents" 0 --> 50
    bar [16, 11, 8, 46, 21]
```

32,767 is `2^15 − 1` — **the maximum number of characters Excel allows in a single
cell**. That signature is unmistakable: the text passed through a spreadsheet
somewhere upstream of this repository, and everything past the limit was silently
discarded before it ever reached Postgres.

Inspecting a truncated document confirms it — the text stops mid-clause:

> `…al van biomassabrandstoffen die in raffinaderijen worden geproduceerd, andere dan
> de combinatie van verwerkingsbedrijven met boilers of warmtekrachtinstallaties`

### Why this matters more than it might appear

- **It is not random.** Long acts are truncated; short ones are not. Long acts are
  systematically the ones with more articles and more obligations.
- **It is invisible to every quality signal in the pipeline.** `text_truncated` only
  fires when *this* pipeline truncates, which it never does (`max_chars = None`). The
  cleaner sees a complete-looking document. The model sees a complete-looking document.
  The verdict engine has no reason to flag it.
- **It biases obligation counts down, and unevenly across strata** — 27% of 2025 and
  2026 acts versus 16% of 2010 acts. Any year-on-year comparison inherits this skew.

### Fix

Trace the ingest path (`backend/scraper.py` → `backend/law_store.py` → `law_chunks`) and
find where an `.xlsx` intermediate sits. Re-ingest from source. As an interim
mitigation, add a detector to `StaatsbladCleaner` and flag the affected documents:

```python
UPSTREAM_TRUNCATION_LIMIT = 32767
if len(raw) >= UPSTREAM_TRUNCATION_LIMIT:
    flags.append("upstream_truncated")
```

---

## 8.2 🔴 The corpus is conditional on the legacy classifier

`export_to_excel.py` states in its docstring that the pull is unconditional, and
explains at length why it must be. The code applies `prediction > 0 AND certainty >=
0.75` in both queries. All 396 exported rows have `prediction = 1`.

Consequences and the fix are in
[chapter 3 §3.5](03-corpus-export.md#35--the-corpus-is-conditional-on-the-legacy-classifier).
In short: **46% is not a population rate**, recall against the legacy classifier is
unmeasurable, and the temporal comparison is exposed to classifier drift.

**Fix:** set `MIN_PREDICTION = -1` and `MIN_CERTAINTY = 0.0`, re-export, re-run. The
columns still travel through, so a classifier-conditional view remains available
downstream — visibly, as the docstring intended.

---

## 8.3 🟠 The historical strata have never been extracted

150 acts — 50 each from 1999, 2005 and 2010 — are exported and cleaned but absent from
every ledger. The ledgers contain only the 246 acts from `2025-full` and `2026-full`.

The stratified sample exists specifically to answer *"has the administrative burden of
Belgian legislation changed over time?"*, and **that question has not been asked yet.**

This is the cheapest high-value next step. The extractor is resumable, so it is one
command:

```python
clean = pd.read_parquet("data/cleaned_law_chunks_temporal.parquet")
ex = ObligationExtractor(model="mistralai/mistral-medium-3-5",
                         ledger_path="data/extraction_ledger_mistral_run2.jsonl")
records = ex.run(clean)      # skips the 246 already done, extracts the 150 remaining
```

Two cautions before reading anything into the result: 1999 and 2005 text may have
different structural conventions than the cleaner's regexes assume (check
`zone_rule = "none"` rates per stratum), and §8.1 and §8.2 both distort cross-year
comparison.

---

## 8.4 🟠 The default model is now Opus 4.8, but the results are Mistral's

```python
DEFAULT_MODEL  = "anthropic/claude-opus-4.8"
FALLBACK_MODEL = "mistralai/mistral-medium-3-5"
```

**Every published figure in these docs was produced by Mistral Medium 3.5**, which is
now the *fallback*, not the default. `ObligationExtractor()` with no `model=` argument
selects Opus 4.8. That is intentional, but it leaves three things to know:

| | |
|---|---|
| **Cost** | ~**$28** for a 246-document run (~2.5M in / ~0.6M out at $5/$25 per M) versus ~$2 on Mistral. Adding the 150 historical acts brings it to roughly $45. |
| **Ledger collision** | The extractor resumes from the ledger. Pointing Opus at `extraction_ledger_mistral_run2.jsonl` skips all 246 documents as already done. **Use a new `ledger_path`** — mixing models in one ledger also destroys the comparison. |
| **Model-string convention** | The OpenRouter slug is `anthropic/claude-opus-4.8` — a **dot**. Mistral uses dashes (`mistral-medium-3-5`). Anthropic's own API ID is `claude-opus-4-8` and is not interchangeable. Verify new slugs against `https://openrouter.ai/api/v1/models`. |

### The earlier Opus failure is now diagnosed — it was billing

This was previously listed here as an unexplained failure. It is not one. Of the 230
errors in `extraction_ledger_opus_partial.jsonl`, **226 are
`Insufficient credits`** from OpenRouter, 2 are `requires more credits, or fewer
max_tokens`, and 2 are JSON decode errors from responses the credit cap truncated.

The account ran dry mid-run. There was no schema incompatibility. The 16 documents
that completed produced 85 obligations at a **0% quote-rejection rate** — a sample far
too small to draw conclusions from, but enough to show the model and the strict-schema
path were both working.

**So the open item is no longer "diagnose the failure" but "fund the account and
re-run."** An Opus run against the same 246 documents would give the first real
cross-model comparison — and, because the quote-rejection check is model-independent,
a second opinion on the 12.3% rejection rate discussed in §8.7.

---

## 8.5 🟠 P × Q is not computed — three pieces are missing

The pipeline identifies administrative burdens. It does not price them. From
[chapter 1 §1.7](01-what-is-an-administrative-burden.md#17-how-ab-is-quantified-p--q):

```mermaid
flowchart TD
    AB["AB = P x Q"]
    P["P = Tariff x Time"]
    Q["Q = Number of businesses x Frequency"]
    AB --> P
    AB --> Q

    T1["<b>Time</b> <br/>⚠️ only 17 of 47 actions have <br/>a DAV standard time"]
    T2["<b>Tariff</b> <br/>⛔ sheet 07 loaded, never applied"]
    Q1["<b>Frequency</b> <br/>✅ extracted per obligation"]
    Q2["<b>Number of businesses</b> <br/>⛔ not in the act text — <br/>needs an external source"]

    P --> T1
    P --> T2
    Q --> Q1
    Q --> Q2

    style Q1 fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style T1 fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style T2 fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style Q2 fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
```

| Gap | Effort | Where it comes from |
|---|---|---|
| 30 missing standard times | moderate | fill sheet `06. AH - Duration`, or derive from comparable actions |
| Tariff not applied | small | sheet `07. Standard Rates` is already loaded; needs a wage-cost + overhead mark-up per target group |
| Target-group sizes | **large** | not in the act text. Needs Statbel / KBO-BCE data joined per sector — this is the real blocker |

`std_minutes_missing` in the obligations sheet already quantifies the first gap per
obligation, so the work can be prioritised by what actually appears in the corpus
rather than by filling the table exhaustively.

---

## 8.6 🟡 56 semi-public obligations remain undecided

Across 12 documents. This is a **deliberate** non-decision — see
[chapter 1 §1.6](01-what-is-an-administrative-burden.md#16-why-semi_public-is-deliberately-left-undecided)
— because SCM Definition A turns on whether the body covers its own costs, which the
act text does not state.

It is nonetheless an open item. 56 obligations is roughly 10% of the current AB count,
so resolving them in either direction moves the headline number.

**Fix:** build a lookup table of the recurring Belgian semi-public bodies —
*ziekenfondsen*, social housing companies, sectoral funds set up by *paritaire
comités*, public-service companies — with a cost-coverage determination per body,
sourced once and reused. Then `duty_bearer` can be matched against it in Python
without asking the model to guess.

---

## 8.7 🟡 The 34% quote-rejection review threshold is a guess

`REVIEW_QUOTE_REJECT_RATE = 0.34`, with the code honestly saying so:

> This is a judgement, not a measured value: it means "more than a third". Once a full
> run exists, set it from the observed distribution and pass it to `scm_verdict`.

A full run now exists. The corpus-wide rejection rate is **12.3%**. The threshold can
be re-derived — for example as a high percentile of the per-document distribution —
rather than left at a round number.

Affects **only the review flag**. Rejected obligations are dropped at validation time
regardless, so changing it surfaces more or fewer documents but recovers nothing.

**Do not re-derive it from the existing runs, though.** Every completed ledger was
produced before the two validation fixes below, so 12.3% is an **upper bound on
fabrication**, not a measurement of it. Re-derive the threshold after the next run.

### Fixed, but only for future runs

Two defects in the verbatim-quote check were corrected in `ab_extractor/main.py`
(see [chapter 5 §5.5](05-llm-extraction.md#55-validation--four-layers)):

| Defect | Effect on completed runs |
|---|---|
| `_norm` did not apply Unicode NFC, while the cleaner NFC-normalises the source. A quote emitted with decomposed accents was rejected as "not found" despite being identical to a reader. **9.9% of kept quotes contain accented characters**, so the failure mode was live throughout. | An unknown share of the 169 rejections may be correct quotes, not hallucinations. |
| The rejected text was discarded on the `continue`; only the message `obligation 6: quote not found in source` was stored. | A near-miss on whitespace, an accent-encoding failure and an outright fabrication are indistinguishable in the ledgers. **The 12.3% cannot be decomposed retroactively.** |

Both are fixed going forward — `_norm` normalises to NFC, and the first 200 characters
of any rejected quote are carried into the `problems` message, `repr`-escaped so
whitespace is visible. The next run will explain its own rejection rate; the existing
ledgers never can.

---

## 8.8 🟡 No ground truth, so no measured accuracy

Every quality signal in the pipeline is **internal**: quote verifiability, vocabulary
conformance, field consistency. None of them measures whether the extraction is
*correct*.

The only external check on record is the pilot review that found the previous approach
correct on 5 of 18 documents. That review is what motivated the current architecture; it
has not been repeated against it.

**Fix:** have a domain expert annotate a stratified sample — 30–50 documents, drawn
across entity levels, act forms and languages — with obligations and AB verdicts, then
report precision and recall at both obligation and document level. Without this, "46%
of acts impose AB" has no error bar.

The `needs_review` sheet is the natural starting point: it is pre-filtered to the cases
the pipeline is least sure about, so expert time spent there yields the most
information per document.

---

## 8.9 🟢 Smaller items

| Item | Detail |
|---|---|
| **Origin categories A/B/C not implemented** | SCM 2004 ch.6 ([chapter 1 §1.9](01-what-is-an-administrative-burden.md#19-the-origin-decision-tree--categories-a-b-c)). The raw material — `act_relation`, `amended_acts` — is already extracted, and Belgian implementing acts usually cite the directive they transpose. This determines whether a burden is nationally reducible at all, which is what a policy audience needs. |
| **Language skew** | 380 nl / 15 de / 1 fr. Belgian federal acts are published in both Dutch and French; this reflects which version the scraper stores. Fine for burden detection, but a French-language reviewer cannot check the corpus in its own language. |
| **`zone_rule = "none"` on 20 documents** | The zone splitter found no enacting formula, no `Art. 1`, and no chapter heading. Those documents are sent to the model whole, including their preamble, and the `Aanhef` guard cannot apply. Worth inspecting as a group. |
| **`unknown` entity on 8 documents** | Down from 93% of *decreten* before the parliament-form patterns were added, but not zero. |
| **`data/` is committed to git** | Ledgers and workbooks — several megabytes of parquet and xlsx — are tracked. Reproducible outputs; consider Git LFS (already configured for `model/`) or a `.gitignore` entry. |
| **`.env` is present in `model_eval/`** | Confirm it is git-ignored and that the OpenRouter key has never been committed. |
| **`venv/` is inside `model_eval/`** | ~9,000 files. Should be ignored, not tracked. |
| **No automated tests** | The regex-heavy cleaner is the natural place for them: a fixture of a dozen documents with known zone boundaries and article counts would catch pattern regressions immediately. |

---

## 8.10 Suggested order of work

```mermaid
flowchart TD
    A["<b>1. Fix the export filter</b> <br/>§8.2 — one constant, unblocks <br/>every population claim"]
    B["<b>2. Extract the historical strata</b> <br/>§8.3 — one command, answers <br/>the question the sample exists for"]
    C["<b>3. Trace the 32,767 truncation</b> <br/>§8.1 — affects 26% of documents <br/>and skews across years"]
    D["<b>4. Expert-annotate a sample</b> <br/>§8.8 — puts an error bar on <br/>everything above"]
    E["<b>5. Resolve semi-public bodies</b> <br/>§8.6 — lookup table, reusable"]
    F["<b>6. Close the P x Q gaps</b> <br/>§8.5 — standard times, then tariffs, <br/>then target-group sizes"]
    G["<b>7. Implement A/B/C origin</b> <br/>§8.9 — turns findings into <br/>actionable policy advice"]

    A --> B --> C --> D --> E --> F --> G

    style A fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style B fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style C fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style D fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style G fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
```

Items 1–3 are cheap and change what the current numbers *mean*. Item 4 is what turns
them from a draft into a measurement. Items 5–7 extend the work.

---

## 8.11 What this pipeline does well

For balance, the things that are genuinely solid:

- **The facts/verdict split.** Every verdict names its rule and quotes its source.
  Policy changes cost a line of Python and no API spend.
- **The verbatim-quote check.** A cheap, effective hallucination guard, and its
  rejection rate is itself a usable quality metric — it fell from 14.8% to 7.4% under
  a prompt change, measured on identical documents.
- **Contradiction detection.** Catches incoherent classification that a verbatim quote
  cannot reveal. It drove contradictions from 123 per 1,000 obligations down to 2.
- **Nothing is silently lost.** Every drop point is counted and surfaced, and failure is
  never encoded as a negative result.
- **Resumability.** Append-only ledger, successes only count as done, last write wins.
  An interrupted run costs one document.
- **The SCM implementation is faithful and cited.** Rules trace to specific pages,
  including the ones easy to miss — the "keep in stock" exemption on p9 and the
  "AB, but not for businesses" branch on p12.

---

**Next:** [9. The prompt, and a worked example →](09-prompt-and-worked-example.md)
