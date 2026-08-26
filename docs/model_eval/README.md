# Administrative Burden Detection — `model_eval`

This folder documents the `model_eval/` pipeline: how Belgian legislation published
in the *Belgisch Staatsblad* is pulled from the database, cleaned, read by a
language model, and turned into a **Standard Cost Model** administrative-burden
verdict that a human can audit line by line.

It is written for someone who has never seen the project. No prior knowledge of the
Standard Cost Model, of Belgian legislative structure, or of the codebase is
assumed.

---

## Read in this order

| # | Document | What it answers |
|---|----------|-----------------|
| 1 | [What is an administrative burden?](01-what-is-an-administrative-burden.md) | Every term: AB, information obligation, content obligation, P × Q, cost categories. The SCM decision trees, including the business/citizen split. |
| 2 | [Pipeline architecture](02-pipeline-architecture.md) | The four stages end to end, what each module owns, where the probabilistic/deterministic boundary sits. |
| 3 | [Corpus export](03-corpus-export.md) | How acts are selected from Postgres, the temporal strata, the sampling seed, and what the legacy classifier filter does to the sample. |
| 4 | [Text cleaning](04-text-cleaning.md) | The six cleaning steps, why each exists, language routing, zone splitting, triage, and the quality gate. |
| 5 | [LLM extraction](05-llm-extraction.md) | The prompt, the response schema, the four hard rules given to the model, and the four-layer validation that follows. |
| 6 | [SCM decision engine](06-scm-decision-engine.md) | How the AB judgement is actually made — in Python, not by the model — and how every rejection is explained. |
| 7 | [Outputs and run history](07-outputs-and-run-history.md) | The reviewer workbook, what each sheet contains, what every run produced, and the current results. |
| 8 | [Limitations and next steps](08-limitations-and-next-steps.md) | What is known to be wrong or incomplete, ranked by how much it affects the numbers. |
| 9 | [The prompt, and a worked example](09-prompt-and-worked-example.md) | The full system prompt verbatim, and one real act traced end to end: source text → model JSON → validation → SCM verdict. |
| 10 | [Workbook data dictionary](10-workbook-data-dictionary.md) | Every sheet and every column of `ab_analysis.xlsx`, what each value means, and how to read blanks correctly. Start here if you were handed the spreadsheet. |
| 11 | [The model sweep: workbooks and grades](11-model-sweep-grades.md) | Eight models over one fixed 150-act set: the per-model workbooks, the grades against the judge's ground truth, and where they all fail in the same direction. |
| 12 | [The two-reader extraction architecture](12-extraction-architecture.md) | The design for large-scale extraction: two blind readers, deterministic reconciliation, and the five experiments that shaped it. What was rejected, and the evidence. |
| 13 | [Extraction pipeline design](13-extraction-pipeline-design.md) | The build specification: every component, what each one is allowed to decide, and the extraction itself as a LangGraph graph with a validation gate on each reader. |

---

## The project in one paragraph

Belgian government acts are published daily in the Staatsblad. Some of them impose
**information obligations** on businesses and citizens — a duty to procure or prepare
information and make it available to an authority or a third party. The cost of
complying with those duties is an **administrative burden (AB)**. This pipeline reads
each act and answers, per act and per obligation: *is there an information
obligation, who bears it, and does it count as AB under the Standard Cost Model?*
The model is only ever asked for **facts**; the AB verdict itself is computed in
Python from those facts, so every verdict is reproducible and every rejection comes
with a stated reason.

---

## The reference document

The methodology is not invented here. It follows:

> **The Standard Cost Model — A framework for defining and quantifying administrative
> burdens for businesses.** International Working Group on Administrative Burdens
> (Denmark, Sweden, Norway, Belgium, the UK, the Netherlands), August 2004.

Local copy referenced throughout these docs as **SCM 2004**, with page numbers.
Pages that matter most:

- **p8** — the definition of administrative burdens, and content vs information obligations
- **p9** — the definition of an information obligation, and the "keep in stock" rule
- **p10** — what counts as *regulation* and as *government*
- **p11** — the two definitions of a *business* (Definition A and Definition B)
- **p12** — **Figure 1, the AB decision tree** (the core of this pipeline)
- **p14** — Figure 2, the cost-of-regulation tree
- **pp20–22** — P × Q, the quantification formula
- **p39** — the origin decision tree (categories A, B, C)
- **p40** — the note that AB on citizens and government are real AB but sit outside the *business* reduction programme
- **pp43–46** — Appendix 2, the 17 information-obligation types

---

## Where the code lives

```
model_eval/
├── data_extraction_from_db/
│   └── export_to_excel.py        Stage 1 — stratified pull from Postgres
├── data_cleaning/
│   └── exported_db_data_cleaning/
│       └── staatsblad_cleaning/
│           └── main.py            Stage 2 — StaatsbladCleaner
├── ab_extractor/
│   └── main.py                    Stage 3 — ObligationExtractor (LLM)
│                                  Stage 4 — scm_verdict (rule engine)
├── ab_taxonomy/
│   └── main.py                    Taxonomy loader (IO types, actions, cost categories)
└── data/
    ├── taxonomy_definitions/Taxonomie_Synthese_EN.xlsx
    ├── law_chunks_temporal.parquet          raw export
    ├── cleaned_law_chunks_temporal.parquet  cleaned corpus
    ├── extraction_ledger_*.jsonl            append-only run ledgers
    └── ab_analysis_*.xlsx                   reviewer workbooks
```

---

## Running it

```bash
cd model_eval
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
```

`.env` must contain the Postgres credentials and the OpenRouter key:

```
POSTGRES_USER=...       POSTGRES_PASSWORD=...   POSTGRES_HOST=...
POSTGRES_PORT=...       POSTGRES_DATABASE=...   POSTGRES_SSLMODE=require
HASSELT_OPENROUTER_API_KEY=sk-or-...
```

Then, in order:

```bash
# 1. export the corpus  ->  data/law_chunks_temporal.parquet
python data_extraction_from_db/export_to_excel.py

# 2. clean it           ->  data/cleaned_law_chunks_temporal.parquet
python data_cleaning/exported_db_data_cleaning/staatsblad_cleaning/main.py

# 3 + 4. extract and judge
python - <<'PY'
import pandas as pd
from ab_extractor import ObligationExtractor, scm_verdict, write_analysis_workbook

clean   = pd.read_parquet("data/cleaned_law_chunks_temporal.parquet")
ex      = ObligationExtractor(model="mistralai/mistral-medium-3-5",
                              ledger_path="data/extraction_ledger.jsonl")
records = ex.run(clean)                 # resumable — safe to re-run
verdicts = scm_verdict(records)         # deterministic, no model involved
write_analysis_workbook(clean, records, verdicts, path="data/ab_analysis.xlsx")
PY
```

Step 3 is **resumable**. The ledger is append-only and only successful records count
as done, so an interrupted run is continued simply by running it again.

---

## Current state, at a glance

| | |
|---|---|
| Corpus exported | **396 acts** — 246 from 2025–2026 (full), 150 from 1999/2005/2010 (samples of 50) |
| Corpus extracted | **246 acts** (2025–2026 only). The three historical strata have **not** been run yet. |
| Obligations extracted | **1,207** kept after validation, from 1,376 returned |
| Acts with administrative burden | **113 / 246** (46%) — 102 business, 20 citizen |
| Qualifying obligations | **550 / 1,207** (46%) |
| Flagged for human review | **80 documents** |
| Model behind these results | `mistralai/mistral-medium-3-5` via OpenRouter |
| Model the code now defaults to | `anthropic/claude-opus-4.8` — a re-run costs ~$28 and needs a **new** ledger path ([§8.4](08-limitations-and-next-steps.md)) |

Full numbers, run by run, in [07 — Outputs and run history](07-outputs-and-run-history.md).

> **Two things to know before you trust a number from this pipeline.** 26% of the
> corpus is truncated at exactly 32,767 characters upstream of this repo, and the
> corpus is conditional on the legacy classifier despite a docstring saying it is
> not. Both are explained in [08 — Limitations](08-limitations-and-next-steps.md).
