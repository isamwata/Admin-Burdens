# 5. LLM extraction

**Module:** `model_eval/ab_extractor/main.py`
**Class:** `ObligationExtractor`
**Output:** `data/extraction_ledger*.jsonl` — one JSON line per document

This is the **only** non-deterministic stage in the pipeline.

---

## 5.1 What the model is and is not asked for

```mermaid
flowchart LR
    subgraph ASKED["✅ The model IS asked for"]
        A1["Where the duty is <br/><i>provision, verbatim quote</i>"]
        A2["Who owes it <br/><i>duty_bearer, duty_bearer_kind</i>"]
        A3["Who receives it <br/><i>recipient, recipient_kind</i>"]
        A4["What kind of duty <br/><i>io_id, cost_category, action</i>"]
        A5["When and how often <br/><i>trigger, frequency</i>"]
        A6["Whether THIS act creates it <br/><i>is_new_here, act_relation</i>"]
    end

    subgraph NOT["❌ The model is NEVER asked for"]
        N1["Is this an administrative burden?"]
        N2["Does this act impose AB?"]
        N3["How much does it cost?"]
    end

    style ASKED fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style NOT fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
```

The system prompt opens by saying so explicitly:

> You extract information obligations from Belgian legislation published in the
> Belgisch Staatsblad. **You do NOT decide whether the act creates an administrative
> burden**; that decision is made separately from the facts you return.

---

## 5.2 The response schema

Enforced at the API boundary via OpenRouter structured outputs, so `io_id`,
`cost_category` and `duty_bearer_kind` are **unforgeable** rather than something
detected after the fact and coerced.

### Document level

| Field | Type | Values |
|---|---|---|
| `act_relation` | enum | `creates_new`, `amends_existing`, `repeals`, `translates`, `approves_plan`, `allocates_budget`, `none` |
| `amended_acts` | string[] | acts this one modifies, as cited in the text |
| `obligations` | object[] | zero or more obligation records |

### Obligation level

| Field | Type | Notes |
|---|---|---|
| `provision` | string | the **parent article** — `Art. 7`, `Art. 6.40`. Not the paragraph. |
| `quote` | string | **verbatim**, 10–300 chars, in the source language |
| `duty_bearer` | string | in the source language |
| `duty_bearer_kind` | enum | `private_business`, `private_individual`, `public_body`, `semi_public`, `unclear` |
| `recipient` | string | who receives the information |
| `recipient_kind` | enum | `public_authority`, `third_party`, `none` |
| `action` | string | short English verb phrase — notify, submit, register, retain, label, publish, apply, produce_on_request |
| `io_id` | enum | one of the 19 taxonomy IO types |
| `cost_category` | enum | `1.1`–`1.3`, `2.1`–`2.3`, `3.1`–`3.5`, `none` |
| `admin_actions` | string[] | AA codes from the 47-action taxonomy |
| `reason` | string | 1–2 sentences in English citing the article, on **why** this `io_id` and `cost_category` |
| `data_items` | string[] | the specific pieces of information required — the SCM *messages* |
| `trigger` | string | what sets the duty off, in the source language |
| `frequency` | enum | `event_triggered`, `annual`, `monthly`, `quarterly`, `per_application`, `one_off`, `continuous`, `other` |
| `keep_available` | boolean | retention duty rather than active submission |
| `is_new_here` | boolean | **this** act creates it, vs. references/amends/translates one created earlier |
| `note` | string | free text |

### Strict-mode rewriting

OpenRouter's strict structured-output mode requires every object to set
`additionalProperties: false` and to list *every* declared property in `required` —
stricter than what is actually wanted, since most obligation fields are genuinely
optional. `_strict_schema()` rewrites the schema accordingly, and the model is told to
emit an empty string or empty list rather than omit a key. `validate()` treats both
identically.

The vocabularies are **not hard-coded**. `IO_IDS`, `AA_IDS` and the cost-category names
are read from `Taxonomie_Synthese_EN.xlsx` at import time by
[`ab_taxonomy`](#59-the-taxonomy-loader), and injected into both the schema and the
prompt text. Edit the workbook, and the prompt and validator follow.

---

## 5.3 The four rules in the prompt

The prompt is long because four specific error classes were observed and each needed a
countermeasure. They are worth reading in full in the source; here is what each does
and why.

### Rule 1 — the recipient rule: information need not be sent anywhere

Direct from SCM 2004 p9. A duty to **retain** records, **hold** a register, **keep** an
emergency plan current, or **be able to produce** a document on demand is a full
information obligation. When it applies:

```
keep_available = true
recipient_kind = public_authority   if an authority may demand it
                 third_party        if a customer/employee/consumer may
                 none               only if genuinely nobody can ever ask
io_id          = IO-13 (Producing), IO-09 (Keeping plans up to date),
                 IO-17 (Registration in register), or IO-04
```

With an explicit anti-abuse clause: *"Do NOT use `keep_available` to smuggle in a
content obligation. 'Install a filter' and 'hold professional liability insurance' are
things to DO or to BE, not information to hold."* The test given is whether what is
retained is **information someone could ask to see**.

**Effect in the current run:** 223 of 1,207 obligations carry `keep_available = true`
— 18%. Without this rule most would have been rejected for having no recipient.

### Rule 2 — the granularity rule: one record per distinct duty

The failure this prevents is **obligation-count inflation**. An article that states one
requirement and then differentiates it across paragraphs is **one** obligation:

```mermaid
flowchart TD
    A["Art. 3/3 — an application dossier must be submitted <br/>§2 contents for a doctor <br/>§3 contents for a psychologist <br/>§4 contents for a speech therapist"]

    W["❌ WRONG — 4 obligation records <br/>provision: Art. 3/3, § 2, § 3, § 4"]
    R["✅ RIGHT — 1 obligation record <br/>provision: <b>Art. 3/3</b> <br/>quote: the span stating the core duty <br/>data_items: [dossier: doctor …, <br/>dossier: psychologist …, …]"]

    A --> W
    A --> R

    style R fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style W fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
```

The test given to the model: **how many times does the duty-bearer actually have to DO
something?** One dossier submitted once is one obligation regardless of how many
paragraphs describe its contents. An application dossier (once, on entry), a monthly
invoice, and a notice of termination are three obligations — different trigger,
different frequency, different act.

This is not cosmetic. Splitting a five-paragraph article into five records
misrepresents how burdensome the act is, and — since Q in the SCM is *frequency × number
of businesses* — would inflate any eventual euro figure fivefold.

The same rule bars three things from producing records at all:

- **Eligibility conditions** that are states of affairs — "must hold professional
  liability insurance" is 1.2, not an obligation to supply information.
- **The substantive professional act** — carrying out an assessment, treating a
  patient, performing an inspection. That is the service. Only the duty to *report* it
  is an information obligation.
- **Duties the text places on the authority** — the Service acknowledging receipt,
  notifying by registered post, monitoring compliance.

### Rule 3 — the quote rule

The most emphatic section in the prompt, headed **READ THIS TWICE**:

> The `quote` field must be a character-for-character copy of a span that is physically
> present in the DOCUMENT text you were given. It is checked automatically: every quote
> is searched for in the source, and any obligation whose quote cannot be found is
> DELETED along with all of your analysis of it.

Specific instructions: do not translate (Dutch stays Dutch even though the rest of the
output is English), do not fix typos or spacing or accents even when the source is
clearly wrong, do not stitch two spans together, do not add ellipses, do not re-wrap.
And the escape hatch:

> If you cannot copy an exact span for an obligation, OMIT that obligation entirely.
> **A missing obligation is a much smaller error than a fabricated quote.**

Only `quote` is bound by this. `reason`, `action` and the descriptive fields are
written in English.

### Rule 4 — the cost-category rule: who pays, not what it looks like

This is the rule the pilot review's central failure required.

> **1.1 does NOT mean "this work is administrative in character".** Filling in a form,
> keeping a register, publishing a notice and sending a report are all
> administrative-LOOKING work no matter who does them. That is not what decides the
> category.
>
> 1.1 means: **A REGULATED PARTY — a business or a citizen — bears the cost of an
> information obligation imposed on it by government.**

The prompt bans a specific sentence:

> Never write this sentence: *"Cost category 1.1 as it is an administrative burden."*
> That is circular and it is the single most common error made here.

And it fixes the **order** of decision:

```mermaid
flowchart TD
    S["Decide duty_bearer_kind FIRST"]
    P{"duty_bearer_kind"}
    PB["<b>public_body</b> <br/>→ cost_category is 2.1, 2.2 or 2.3 <br/><b>NEVER 1.1. No exceptions.</b>"]
    PR["<b>private_business / private_individual</b> <br/>→ 1.1 information obligation <br/>1.2 behavioural requirement <br/>1.3 cooperating with enforcement <br/>3.x paying"]
    SP["<b>semi_public</b> <br/>→ judge by whether it acts in a <br/>market capacity; say so in `reason`"]

    S --> P
    P --> PB
    P --> PR
    P --> SP

    style PB fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style PR fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style SP fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

The prompt then enumerates the public bodies most often mistaken for regulated
parties, because their work looks so administrative:

- A ministry, agency, institute or commission **or its director** acting officially. A
  duty on *"de directeur van het Instituut"* to publish, register or report is 2.2.
- **A public employer dealing with its own staff.** A public institute that must post
  its work regulations, hold a register of comments, or give employees a copy on
  request is spending public money to run itself — 2.2. *A private employer doing
  exactly the same thing would be 1.1.*
- Judicial and administrative officers: a magistrate, a *griffier*, an inspector, a
  municipal official, *"de bevoegde overheid"*.
- A municipality, province or region carrying out an assigned task.

And the test to apply when unsure:

> If this actor stopped existing, would the cost move to a business or a citizen, or
> would it simply disappear along with the public function? If it disappears with the
> public function, the actor is a public body and it is 2.x.

**Effect:** 302 of 1,207 obligations (25%) are correctly identified as falling on
public bodies and assigned 2.x. That is a quarter of the extracted material that would
have inflated the AB count under a naïve reading.

---

## 5.4 Provider and transport

| Setting | Value | Reason |
|---|---|---|
| Endpoint | `https://openrouter.ai/api/v1/chat/completions` | one key, many providers, easy A/B |
| HTTP client | `urllib` from the standard library | keeps the dependency set unchanged |
| `DEFAULT_MODEL` | `anthropic/claude-opus-4.8` | 1M context, supports structured outputs. **Note the dot** — see below |
| `FALLBACK_MODEL` | `mistralai/mistral-medium-3-5` | ~3× cheaper; **the model every completed run actually used** |

> ⚠️ **Two model-string conventions coexist in this file.** OpenRouter spells
> Anthropic versions with a **dot** (`anthropic/claude-opus-4.8`) and Mistral versions
> with **dashes** (`mistralai/mistral-medium-3-5`). Written the other way round, each
> is a 404. Separately, Anthropic's own API calls this model `claude-opus-4-8` — that
> ID is for `api.anthropic.com` and is **not** interchangeable with the OpenRouter
> slug. Verify a new slug against `https://openrouter.ai/api/v1/models` rather than
> inferring it.
| `temperature` | `0.0` | removes avoidable variance |
| `seed` | `7`, suppressed for `anthropic/` | Anthropic has no `seed` parameter; OpenRouter rejects or ignores unimplemented parameters |
| `max_tokens` | 8,000 | |
| `timeout` | 180 s | |
| Transport retries | 4, exponential backoff capped at 30 s, on `{408, 409, 429, 500, 502, 503, 504}` | |
| Application retries | 3, linear backoff | wraps parse and validation failures too |

> Neither `temperature=0` nor `seed` makes the model deterministic — OpenRouter's
> routing alone can change the answer between runs. They remove avoidable variance;
> the ledger records what was actually returned.

Three failure modes handled explicitly:

- **HTTP 400 on `json_schema`** — a provider that cannot honour the schema gets one
  retry in plain `json_object` mode rather than losing the document. `validate()` still
  enforces the vocabularies downstream.
- **HTTP 200 with an error body** — OpenRouter can answer 200 when the upstream
  provider fails mid-stream. That is not an HTTP-level failure and is detected
  separately.
- **Empty content** — raises with the `finish_reason` attached, and the hint to raise
  `max_tokens` if it is `length`.

### No truncation by default

`max_chars = None`. The full document is always sent:

> Mistral Medium 3.5 has a 262k-token window and the longest act in the corpus is ~34k
> characters, so truncating buys nothing and costs whichever obligations sat in the
> tail.

If a cap *is* set and it bites, the record says `text_truncated = true`, a warning is
printed with the exact character counts, and the document is flagged for review — never
quietly shortened.

---

## 5.5 Validation — four layers

`ObligationExtractor.validate()` runs on every response before it reaches the ledger.

```mermaid
flowchart TD
    IN["Model response — obligations[]"]

    L1{"<b>1. Quote present <br/>and ≥ 10 chars?</b>"}
    L2{"<b>2. Quote found verbatim <br/>in the source text?</b> <br/><i>NFC-normalised, <br/>whitespace-insensitive, <br/>case-insensitive</i>"}
    L3["<b>3. Vocabulary check</b> <br/>duty_bearer_kind → 'unclear' <br/>io_id → 'IO-oth' <br/>cost_category → 'none' <br/>unknown AA codes stripped"]
    L4["<b>4. Contradiction check</b> <br/>only when cost_category == 1.1"]

    DROP["<b>DELETED</b> <br/>counted in n_quotes_rejected"]
    COERCE["counted in n_fields_coerced"]
    FLAG["<b>quality_flags</b> written onto the record <br/>counted in n_contradictions <br/><i>nothing is coerced</i>"]
    KEEP["kept"]

    IN --> L1
    L1 -- no --> DROP
    L1 -- yes --> L2
    L2 -- no --> DROP
    L2 -- yes --> L3
    L3 --> COERCE --> L4
    L4 -- "contradiction found" --> FLAG --> KEEP
    L4 -- "consistent" --> KEEP

    style DROP fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style FLAG fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style KEEP fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
```

### Layer 2 — the hallucination check

A quote that cannot be found verbatim is a **fabricated provision**. This is the
cheapest hallucination check available and costs one string search per obligation.

```python
def _norm(s: str) -> str:
    """Whitespace- and case-insensitive form, for substring checks."""
    return re.sub(r"\s+", " ",
                  unicodedata.normalize("NFC", s or "")).strip().lower()


haystack = _norm(source_text)          # normalised once, per document

if not quote or len(quote) < 10:                        # gate 1: length floor
    problems.append(f"obligation {i}: quote missing or too short: "
                    f"{quote[:200]!r}")
    n_quote_rejected += 1
    continue                                            # obligation discarded

if _norm(quote) not in haystack:                        # gate 2: substring test
    problems.append(f"obligation {i}: quote not found in source: "
                    f"{quote[:200]!r}")
    n_quote_rejected += 1
    continue                                            # obligation discarded
```

**What it searches.** `source_text` is the string actually sent to the model, not
`raw_text` and not the database row. If `max_chars` were ever set and bit, a quote from
the discarded tail would correctly fail — the model could not legitimately have seen it.

**Normalisation, and why each part is needed.** Applied to both sides:

| Step | Reason |
|---|---|
| `unicodedata.normalize("NFC", …)` | The cleaner NFC-normalises the source; the model's output is not normalised at all. `é` can be precomposed (`U+00E9`) or decomposed (`U+0065 U+0301`) — byte-different, identical to a reader. **9.9% of kept quotes contain accented characters**, so without this a real quote can be rejected as fabricated. |
| `re.sub(r"\s+", " ", …)` | The cleaner *injects* newlines before `Art. N`, `§`, `HOOFDSTUK` and `1°`. A quote spanning one of those boundaries has a newline in the source where the model wrote a space. Obligations sit at exactly these boundaries. |
| `.strip().lower()` | Leading/trailing noise and casing carry no legal meaning. |

**Failure discards the whole obligation, not just the quote.** The `continue` fires
before `kept.append(ob)`, so `duty_bearer_kind`, `cost_category`, `io_id` and the
reasoning all go with it. The prompt states this explicitly, which turns the rule into
an incentive rather than a silent filter.

### What the check catches — measured

Run against a real accepted quote from NUMAC 2025001995:

| Mutation | Result |
|---|---|
| exact copy | ✅ passes |
| extra whitespace and newlines injected | ✅ passes |
| entirely UPPERCASED | ✅ passes |
| accents decomposed (NFD) | ✅ passes *(after the NFC fix; failed before)* |
| paraphrased | ❌ rejected |
| translated to English | ❌ rejected |
| one word deleted mid-quote | ❌ rejected |
| `...` inserted in the middle | ❌ rejected |

It catches every failure mode the prompt's quote rule warns against, and tolerates only
the reformatting the cleaner itself introduced.

### What it cannot catch

The check proves the span **exists in the document**. It proves nothing else:

- A verbatim quote attached to the **wrong `provision`** passes.
- A verbatim quote that is correctly copied but **wrongly classified** passes — that is
  what layer 4 and the rule engine are for.
- A verbatim quote lifted from the **`Aanhef`** passes. Only the prompt discourages it.

It is a hallucination check, not a correctness check.

### Rejection rates, and a caveat about them

**169 of 1,376 obligations in the production run — 12.3%.**

That figure was measured under the *previous* `_norm`, which did not apply NFC. Some
unknown share of those 169 may have been correct quotes rejected on accent encoding
rather than fabrications. The rejected text was also not stored at the time, so **the
12.3% cannot be decomposed retroactively** — the evidence was discarded on the
`continue`.

Both are now fixed: `_norm` applies NFC, and the rejected text (first 200 characters,
`repr`-escaped so newlines are visible) is carried into the `problems` message. The next
run will be able to explain its own rejection rate. Until then, treat 12.3% as an upper
bound on fabrication.

### Layer 4 — contradiction detection

This catches a class of error layer 2 cannot see: **the quote can be perfectly verbatim
and the classification still incoherent.** Two contradictions are checked, both only
when the model claimed `cost_category = 1.1`:

| Contradiction | Why it is one |
|---|---|
| `1.1` **and** `recipient_kind = none` **and** `keep_available = false` | 1.1 asserts an information obligation; nobody receives it and nothing is retained, so no information moves. |
| `1.1` **and** `duty_bearer_kind = public_body` | 1.1 asserts a burden on a regulated party; `public_body` says it is the government's own cost, which is 2.x. |

The `keep_available` exemption in the first is exactly SCM 2004 p9: a retention duty
legitimately has no addressee until someone asks.

**Nothing is coerced here.** There is no way to tell which side of the contradiction is
the mistake, so the record is flagged with a human-readable `quality_flags` entry and a
person decides.

### The statistics block

Every record carries:

```json
{
  "n_obligations_returned": 8,
  "n_obligations_kept":     7,
  "n_quotes_rejected":      1,
  "quote_reject_rate":      0.125,
  "n_fields_coerced":       0,
  "n_contradictions":       0
}
```

The docstring explains why per-document counts and not just a global tally:

> A dropped obligation is silent data loss otherwise: the document ends up looking like
> it has no obligations, which is indistinguishable from a document that genuinely has
> none, and that biases the AB rate downward.

---

## 5.6 The ledger

An **append-only JSONL** file, one line per extraction attempt.

```mermaid
flowchart TD
    START["run(df)"]
    D["_done() — read the ledger, <br/>collect numacs with error == null"]
    T["todo = corpus − done"]
    L{"for each document"}
    E["extract_one()"]
    A["_append() — one JSON line, <br/>written immediately"]
    F["load_ledger() — <br/>drop_duplicates(numac, keep='last')"]

    START --> D --> T --> L --> E --> A --> L
    L -- done --> F

    style A fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

Three properties that matter:

**Only successes count as done.** The `_done()` docstring records the bug this fixed:

> A failed record must not count as done. Treating it as done meant a run interrupted
> by rate limiting or an exhausted account could never be completed by re-running: the
> failures were already in the ledger, so resume skipped exactly the documents that
> still needed work.

**Last occurrence wins.** A retried document appears twice — the failure and the later
success. `drop_duplicates(keep="last")` means a resumed run reports the success.

**Written immediately, not batched.** A crash at document 240 of 246 loses one
document, not 240.

**The ledger is the audit trail.** It records the model name, character counts,
validation statistics, the full problems list, and every extracted field. Stage 4 can
be re-run against it any number of times at zero API cost — which is exactly what makes
the rule-engine changes in [chapter 6](06-scm-decision-engine.md) cheap.

---

## 5.7 What the current run produced

From `extraction_ledger_mistral_run2.jsonl` — 246 documents, `mistralai/mistral-medium-3-5`:

| Metric | Value |
|---|---|
| Documents processed | 246 |
| Extraction errors | **0** |
| Obligations returned | 1,376 |
| Obligations kept | **1,207** |
| Rejected on the quote check | 169 (12.3%) |
| Fields coerced | 0 |
| Contradictions flagged | 2 |

### Field distributions across the 1,207 kept obligations

**Cost category** — the 1.1 vs 2.x split working as designed:

| Code | Count | Share |
|---|---|---|
| 1.1 Administrative burdens | 843 | 70% |
| 2.2 Government operational management | 310 | 26% |
| 1.3 Enforcement-related (actor side) | 35 | 3% |
| 1.2 Substantive compliance | 9 | 1% |
| 2.3, 3.2, 2.1, none | 10 | <1% |

**Duty bearer:**

| Kind | Count |
|---|---|
| `private_business` | 777 |
| `public_body` | 302 |
| `private_individual` | 71 |
| `semi_public` | 56 |
| `unclear` | 1 |

**Recipient:** `public_authority` 935 · `third_party` 156 · `none` 116
**Retention duties:** `keep_available = true` on 223
**Newly created here:** `is_new_here = true` on 838; inherited on 369

**Act relation**, at document level (246 acts): `amends_existing` 170 · `creates_new`
54 · `approves_plan` 15 · `allocates_budget` 6 · `translates` 1. Per obligation:
`amends_existing` 743 · `creates_new` 377 · `approves_plan` 86 · `translates` 1.

**65 of the 246 acts (26%) yielded no obligations at all** — a legitimate and common
outcome, and one the prompt explicitly permits: *"An empty obligations list is a valid
and common answer… Do not invent obligations to fill the schema."*

**Frequency:** `event_triggered` 471 · `per_application` 264 · `one_off` 230 ·
`continuous` 121 · `annual` 101 · other 20

**Top information-obligation types:**

| IO | Name | Count |
|---|---|---|
| IO-01 | Notification | 322 |
| IO-06 | Periodic reports | 154 |
| IO-02 | Permit application | 154 |
| IO-13 | Producing | 103 |
| IO-04 | Registrations & measurements | 100 |
| IO-12 | Providing information to third parties | 70 |
| IO-17 | Registration in register | 69 |
| IO-10 | Cooperation with audits | 51 |
| IO-oth | Other | 40 |
| IO-08 | Applying for permission | 38 |

`IO-oth` at 40 of 1,207 (3.3%) is a healthy residual rate — high enough to show the
model uses it rather than forcing bad fits, low enough to show the taxonomy covers the
corpus.

---

## 5.8 Model comparison

| Model | Documents | Errors | Obligations kept | Quote-rejection rate |
|---|---|---|---|---|
| `mistralai/mistral-medium-3-5` | 246 | 0 | 1,207 | 12.3% |
| `anthropic/claude-opus-5` | 246 | **230** | 85 (from 16 docs) | **0%** |

### The Opus run failed on billing, not on capability

The abandoned Opus run is preserved as `extraction_ledger_opus_partial.jsonl` and
`ab_analysis_OPUS_FAILED_DO_NOT_USE.xlsx`. Reading the stored `error` strings shows
what actually happened:

| Error | Documents |
|---|---|
| `Insufficient credits. Add more using openrouter.ai/settings/credits` | **226** |
| `This request requires more credits, or fewer max_tokens` | 2 |
| `JSONDecodeError: Unterminated string` — response truncated by the credit cap | 2 |

**The OpenRouter account ran out of credits mid-run.** There is no schema
incompatibility and no transport problem. The 16 documents that completed before the
balance ran out produced 85 obligations with a **0% quote-rejection rate** — better
than Mistral's 12.3% on the same corpus, on a sample far too small to conclude
anything from, but enough to show the model was working.

The workbook is named `..._OPUS_FAILED_DO_NOT_USE.xlsx` because 230 of its 246
document rows carry `error` and therefore `ab = None`. That naming reflects the
output, not the model.

### The current default is Opus 4.8

`DEFAULT_MODEL` is now `anthropic/claude-opus-4.8`, so
`ObligationExtractor()` with no `model=` argument selects Opus, not Mistral. Two
consequences:

- **Cost.** A full 246-document run is roughly **$28** (~2.5M input tokens, ~0.6M
  output, at $5/$25 per million). The same run on Mistral is ~$2. Extracting the 150
  historical acts as well brings the total to roughly $45.
- **The existing ledgers are Mistral's.** The extractor resumes from the ledger and
  skips anything already recorded, so pointing Opus at
  `extraction_ledger_mistral_run2.jsonl` would skip all 246 documents as done. Use a
  new `ledger_path` for an Opus run — mixing two models in one ledger also destroys
  the comparison.

---

## 5.9 The taxonomy loader

**Module:** `model_eval/ab_taxonomy/main.py`

Reads `Taxonomie_Synthese_EN.xlsx` so the codes the pipeline uses are the ones in the
taxonomy, not a copy that drifts. Four sheets matter:

| Sheet | Supplies | Rows |
|---|---|---|
| `03. Regulatory Burden - Types` | cost categories | 28 |
| `04. Information Obligations` | the IO types the model classifies into | 19 |
| `05. AH - Master` | administrative actions in 11 phases | 47 |
| `06. AH - Duration` | DAV standard times per action | **17 of 47 populated** |
| `07. Standard Rates` | hourly rates | loaded, not yet applied |

### The header guard

The sheets carry banner rows above the real header and no stable machine-readable
column names, so columns are addressed **positionally**. That works until someone
inserts a column, at which point every field silently shifts by one and the pipeline
keeps running with `description` in the `io_name` slot.

`_read()` therefore takes an `expect_headers` map pinning each relied-on column to text
that must appear in the header row, and raises a detailed error naming the mismatched
columns if the layout changes. A reordered workbook fails **loudly here** instead of
quietly corrupting every downstream classification.

### Prompt generation

`io_prompt_block()` and `cost_prompt_block()` render the taxonomy directly into the
system prompt at import time. The model's controlled vocabulary and the validator's
controlled vocabulary are therefore the same object by construction — they cannot
diverge.

---

**Next:** [6. SCM decision engine →](06-scm-decision-engine.md)
