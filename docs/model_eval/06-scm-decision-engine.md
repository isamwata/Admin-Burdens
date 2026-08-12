# 6. The SCM decision engine

**Module:** `model_eval/ab_extractor/main.py`
**Functions:** `obligation_is_ab()` → `scm_verdict()` → `combine()` → `obligations_table()`

> No model is involved in this chapter. Everything here is deterministic Python
> applied to the stored ledger, and can be re-run any number of times at zero cost.

> **Numbers in this chapter.** §6.1 quotes the Opus 4.8 run over the 246-act
> 2025-2026 corpus. §6.2 and §6.6 still carry the counts from the earlier Mistral
> run and have not yet been refreshed; the rules they describe are unchanged, only
> the tallies are stale.

---

## 6.1 The whole call in one place

Before the detail, the short answer to "how does the code decide AB or not AB".

**The model never makes the call.** It fills in six fields per obligation and supplies
a quote that proves the obligation exists. Everything after that is deterministic
Python. Three stages stand between a model response and an act-level verdict, and an
obligation must survive all three.

```mermaid
flowchart TD
    M["Model returns N obligations <br/>each with a quote and 6 classification fields"]

    subgraph S1["Stage 1 — evidence gate (main.py:813)"]
        Q{"Is the quote verbatim <br/>in the source text?"}
        DROP["<b>Dropped.</b> Never reaches <br/>the decision tree at all."]
    end

    subgraph S2["Stage 2 — SCM tree, per obligation (main.py:1044)"]
        T{"Passes all five <br/>SCM checks?"}
        REJ["<b>Not AB.</b> Every failing check <br/>is recorded in rule_reason."]
        HIT["<b>Qualifying obligation</b> <br/>scope = business or citizen"]
    end

    subgraph S3["Stage 3 — roll up to the act (main.py:1187)"]
        ANY{"Any qualifying <br/>obligation at all?"}
        YES["<b>ab = True</b>"]
        NO["<b>ab = False</b>"]
    end

    M --> Q
    Q -- no --> DROP
    Q -- yes --> T
    T -- no --> REJ
    T -- yes --> HIT
    HIT --> ANY
    REJ --> ANY
    ANY -- yes --> YES
    ANY -- no --> NO

    style DROP fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style REJ fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style HIT fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style YES fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
```

### Stage 1 — the evidence gate

Covered in full in [chapter 5 §5.5](05-llm-extraction.md#55-validation--four-layers). It belongs in this chapter's
chain because it runs *before* any SCM reasoning and silently changes the input to it.
Every obligation must carry a quote that appears **verbatim in the source text**
(`main.py:813`). Whitespace and case are normalised and both sides are NFC-normalised;
nothing else is forgiven. An obligation whose quote is not found is dropped entirely.

This is not a formality. It removed 12.3% of Mistral's obligations and 0.3% of Opus's,
and an act can reach "no AB" purely because nothing survived here. That is exactly what
the `needs_review` flag in [§6.3](#five-review-triggers) exists to surface.

### Stage 2 — the five checks

An obligation qualifies only if it passes **all five**:

| # | Check | Rejected when | SCM source |
|---|---|---|---|
| 1 | `cost_category == "1.1"` | it is a compliance cost, not an administrative burden | Figure 1, Q1 |
| 2 | `duty_bearer_kind` ∈ `{private_business, private_individual}` | `public_body` (state paperwork is not AB), or `semi_public` (undecidable) | Figure 1, Q3 |
| 3 | has a recipient, **or** `keep_available` is true | `recipient_kind == "none"` and no keep-in-stock duty, so nobody is ever informed | p9 |
| 4 | `is_new_here` is true | the duty is inherited from an earlier act | not in SCM |
| 5 | `act_relation` ∉ `{translates, allocates_budget, repeals, none}` | the act creates nothing | not in SCM |

Figure 1's Q2, "does it stem from government regulation", is satisfied by construction:
everything in the corpus was published in the Staatsblad.

### Stage 3 — the act-level rule

```python
"ab": bool(hits),
```

That is the entire act-level rule. **One qualifying obligation is enough.**
`ab_business` and `ab_citizen` are then set independently by counting scopes, so a
single act can be both.

### Two things that are *not* part of the verdict

**`needs_review` never changes `ab`.** It is computed alongside the verdict and reports
on the strength of the evidence, not on its conclusion. A confirmed act can be flagged
and an unconfirmed act can be clean.

**Errored acts get `ab = None`, not `False`.** They are excluded from the denominator
rather than counted as misses. This is why the Opus run's precision figure of "119 of
246" counts only acts that actually returned a response, and why the failure branch in
`scm_verdict` emits every column the success branch does.

### What the model actually contributes

The language model's entire contribution to the AB decision is these six fields per
obligation, plus the quote that proves the obligation is really in the text:

`cost_category` · `duty_bearer_kind` · `recipient_kind` · `keep_available` ·
`is_new_here` · `act_relation`

Change the rules below and every past run can be re-judged from the stored ledger at
zero cost. Change the model and everything must be re-extracted. That split is the
main reason the judgement lives in Python.

---

## 6.2 `obligation_is_ab()` — the SCM tree in code

This is the direct implementation of SCM 2004 Figure 1 (p12), extended with the
inherited-obligation check.

```python
def obligation_is_ab(ob, act_relation, bearers=AB_BEARERS_WIDE) -> (bool, str, str):
    reasons = []
    kind = ob.get("duty_bearer_kind")

    # Check 1 — is it an information obligation borne by a regulated party?
    if ob.get("cost_category") != "1.1":
        reasons.append(f"cost_category={ob.get('cost_category')} is not 1.1 ...")

    # Check 2 — who does it fall on?
    if kind == "public_body":
        reasons.append("duty falls on a public body acting officially")
    elif kind == "semi_public":
        reasons.append("semi_public bearer: counts only if it acts in a "
                       "market capacity — needs review")
    elif kind not in bearers:
        reasons.append(f"duty_bearer_kind={kind} out of scope")

    # Check 3 — does information actually move? (SCM 2004 p9 exemption)
    if ob.get("recipient_kind") == "none" and not ob.get("keep_available"):
        reasons.append("no recipient and no duty to keep the information "
                       "available: not an information obligation")

    # Check 4 — is it created HERE?
    if not ob.get("is_new_here"):
        reasons.append("obligation inherited from an earlier act")
    if act_relation in NON_CREATING:
        reasons.append(f"act_relation={act_relation} creates nothing")

    if reasons:
        return False, "; ".join(reasons), ""

    scope = AB_BEARER_SCOPE.get(kind, "")
    return True, f"information obligation on a {scope}, created here", scope
```

Mapped back to the source:

| Check | SCM 2004 | Implemented by |
|---|---|---|
| Is there an information obligation? | Figure 1, Q1 | `cost_category == "1.1"` and check 3 |
| Does it stem from government regulation? | Figure 1, Q2 | **satisfied by construction** — everything in the corpus is published in the Staatsblad |
| Does it relate to businesses? | Figure 1, Q3 | `duty_bearer_kind` → `scope` |
| — | (not in SCM) | `is_new_here` and `act_relation` |

### Why every failing check is reported

The function does **not** short-circuit on the first failure. The docstring states the
reason:

> Short-circuiting made a record rejected on shaky ground look identical to one
> rejected on solid ground: an obligation can fail because the model mislabelled
> `recipient_kind` **AND** because it is a cross-reference to a duty created elsewhere,
> and only the second is a reason to be confident in the rejection.

This is what makes the `rule_reason` column reviewable. In the current run:

| Rejection reason (top 5) | Obligations |
|---|---|
| obligation inherited from an earlier act | 249 |
| not 1.1; duty falls on a public body acting officially | 195 |
| not 1.1; public body; **and** inherited | 68 |
| not 1.1; public body; **and** no recipient / nothing retained | 22 |
| cost_category=1.3 is not 1.1 | 22 |

A reviewer scanning this list can see instantly that the two big rejection classes are
*inherited obligations* and *public-body duties*, and that 68 of them fail on both
grounds at once — a rejection you can be confident in.

### Scope, not a gate

```python
AB_BEARERS         = {"private_business"}
AB_BEARERS_CITIZEN = {"private_individual"}
AB_BEARERS_WIDE    = AB_BEARERS | AB_BEARERS_CITIZEN     # the default
```

The comment records the reasoning:

> SCM 2004 Figure 1 branches on "Does the information obligation relate to businesses?"
> and sends the NO branch to "AB, but not for businesses" — **not** to "no AB". Citizen
> obligations are administrative burden; they are simply outside the business-AB
> reduction programme, which appendix 1 (p40) says must be targeted separately. So
> scope is recorded rather than collapsed.

Passing `bearers=AB_BEARERS` gives the business-only reading. Both are reported:

| Reading | Documents with AB |
|---|---|
| `AB_BEARERS_WIDE` (default) — business + citizen | **113** / 246 |
| `AB_BEARERS` — business only | **102** / 246 |

`semi_public` is deliberately absent from both sets. See [chapter 1 §1.6](01-what-is-an-administrative-burden.md#16-why-semi_public-is-deliberately-left-undecided).

### `NON_CREATING`

```python
NON_CREATING = {"translates", "allocates_budget", "repeals", "none"}
```

Any obligation appearing in an act of one of these kinds is **inherited, not created
here**. A translation restates duties created by the original. A budget allocation
creates no duty on a regulated party. A repeal removes rather than imposes.

Note `amends_existing` is **not** in this set. An amending act genuinely can create a
new obligation inside a quoted insert — which is precisely why the cleaner protects
quoted text and the model is asked for `is_new_here` per obligation rather than
per act.

---

## 6.3 `scm_verdict()` — rolling up to the document

One row per document, aggregating its obligations:

```mermaid
flowchart TD
    R["One ledger record"]
    ERR{"error set?"}
    FAIL["<b>ab = None</b> (never False) <br/>needs_review = True <br/>review_reason = 'extraction failed: …' <br/><i>every column the success branch <br/>emits is present, with zeros</i>"]
    OBS["Apply obligation_is_ab() <br/>to each obligation"]
    COUNT["n_ab_business · n_ab_citizen <br/>n_semi_public_pending <br/>io_ids of qualifying obligations"]
    VERD["ab = any qualified <br/>ab_business · ab_citizen <br/>ab_scope ∈ {business, citizen, <br/>business+citizen, ''}"]
    REVIEW["Five independent review triggers"]

    R --> ERR
    ERR -- yes --> FAIL
    ERR -- no --> OBS --> COUNT --> VERD --> REVIEW

    style FAIL fill:#4a2f2f,stroke:#8b5a5a,color:#ffffff
    style VERD fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style REVIEW fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

### The document `reason` string

Three shapes, so a reviewer can tell at a glance which situation they are in:

| Situation | `reason` |
|---|---|
| At least one qualifying obligation | `"3 qualifying obligation(s) (2 business, 1 citizen); first: Art. 7 on de werkgever"` |
| No obligations extracted at all | `"no information obligation found"` |
| Obligations extracted, none qualified | the **deduplicated set** of rule reasons, joined |

The third is the informative case: it tells you *why* an act with visible duties still
scored no AB.

### The failure branch carries every column

The error branch emits every key the success branch emits, filled with zeros and
`None`. The comment explains why this is not defensive noise:

> When a whole run fails, these are the only rows in the frame, and a missing column
> turns a reported failure into an `AttributeError` three functions away.

### Five review triggers

A document is flagged when its **evidence base is weak — independently of what the
verdict came out as**:

| Trigger | Condition | Why |
|---|---|---|
| High quote-rejection rate | ≥ 34% of returned obligations failed the verbatim check | "no AB" here may just mean "nothing survived validation" |
| Total rejection | rejections occurred **and** zero obligations survived | "no obligation" is unproven |
| Truncation | `text_truncated` | obligations may sit in the discarded tail |
| Contradictions | `n_contradictions > 0` | classification fields disagree with each other |
| Semi-public bearers | `n_semi_public_pending > 0` | undecidable from the text |

The 34% threshold (`REVIEW_QUOTE_REJECT_RATE = 0.34`) is honestly labelled in the code:

> This is a judgement, not a measured value: it means "more than a third". Once a full
> run exists, set it from the observed distribution and pass it to `scm_verdict`.

A full run now exists — the observed corpus-wide rejection rate is 12.3% — so this
threshold can and should be re-derived. It affects **only the flag**; rejected
obligations are dropped at validation time regardless, so lowering it surfaces more
documents but recovers nothing.

---

## 6.4 `combine()` — joining verdicts back onto the corpus

Two failure modes are handled explicitly.

**Column collision.** Any column present in both the cleaned corpus and the verdicts is
dropped from the corpus copy before the merge. A silent pandas `_x`/`_y` suffix would
break every downstream column reference.

**Missing verdicts.** A document with no verdict row — never extracted, or dropped from
the ledger — keeps `ab = NA`, is flagged, and gets `reason = "not assessed"`. It is
**never read as a negative.**

**Disposition is advisory.** `gated_unknown` documents get their review reason
*appended*, not substituted:

> The earlier version forced `ab=False` for triaged acts and `ab=None` for gated ones,
> which meant the cleaner's parse quality was silently deciding substantive outcomes for
> a quarter of the corpus.

---

## 6.5 `obligations_table()` — the sheet a reviewer actually reads

One row per obligation, joining three sources: the cleaned corpus metadata, the
extracted facts, and the taxonomy labels.

```mermaid
flowchart LR
    C["Cleaned corpus <br/><i>title, entity, act_form, <br/>act_date, pub_date_iso, url</i>"]
    L["Ledger obligations <br/><i>provision, quote, all SCM fields</i>"]
    T["Taxonomy <br/><i>io_name, io_cluster, <br/>cost_category_name, <br/>action names, standard minutes</i>"]
    R["obligation_is_ab() <br/><i>counts_as_ab, ab_scope, rule_reason</i>"]
    OUT["One row per obligation <br/>~35 columns"]

    C --> OUT
    L --> OUT
    T --> OUT
    R --> OUT

    style OUT fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

The design goal, from the docstring:

> Each row names the article it came from and quotes the sentence verbatim, so any
> classification can be checked against the source **without opening the act**.

### The two reason columns

Every row carries both:

| Column | Written by | Says |
|---|---|---|
| `model_reason` | the LLM | why *this* `io_id` and `cost_category` were chosen, citing the article |
| `rule_reason` | `obligation_is_ab()` | why the SCM tree accepted or rejected it |

When a verdict looks wrong, these two columns localise the error immediately: if
`model_reason` is wrong, a *fact* is wrong and the prompt needs work; if `model_reason`
is right and `rule_reason` still rejects, a *rule* is wrong.

### The P-side seed

`std_minutes_known` sums the DAV standard times of the obligation's administrative
actions, and `std_minutes_missing` counts how many had no standard time. With only
**17 of 47 actions** carrying a time, `std_minutes_missing` is usually non-zero — which
is exactly the point. It quantifies the gap that has to be closed before P × Q can be
computed, per obligation.

### Both dates, deliberately

`act_date` (signature, off the title) and `pub_date_iso` (publication) are both carried:

> the strata are cut on publication but the act is dated by signature.

---

## 6.6 Results of the current run

`extraction_ledger_mistral_run2.jsonl`, 246 documents from 2025–2026.

### Document level

| | Count | Share |
|---|---|---|
| Documents assessed | 246 | |
| **Documents with administrative burden** | **113** | **46%** |
| — with business AB | 102 | 41% |
| — with citizen AB | 20 | 8% |
| Documents with no AB | 133 | 54% |
| Flagged `needs_review` | 24 by the verdict engine; **80** in the workbook after `disposition` is folded in | |
| With pending semi-public obligations | 12 | 5% |

### Obligation level

| | Count | Share |
|---|---|---|
| Obligations extracted and validated | 1,207 | |
| **Qualifying as AB** | **550** | **46%** |
| — business scope | 518 | 43% |
| — citizen scope | 32 | 3% |
| Not qualifying | 657 | 54% |

Note the coincidence: 46% at both document and obligation level. They are independent
measures — a document qualifies if *any* of its obligations does — and their agreeing
is a property of this corpus, not a constraint of the method.

### Where the 657 rejections come from

Rejections classified by their **primary** ground (an obligation can fail several
checks at once; each is counted here under the first that applies):

```mermaid
pie showData
    title Primary ground for rejecting 657 obligations
    "Public body — government's own cost, 2.x" : 302
    "Inherited from an earlier act" : 250
    "Semi-public — needs human review" : 56
    "Enforcement cooperation, 1.3" : 34
    "Substantive compliance, 1.2" : 9
    "Financial cost, 3.x" : 2
    "Other" : 4
```

Because rejections compound, the totals by *any* mention are higher:

| Ground | Obligations failing on it |
|---|---|
| Inherited from an earlier act | 369 |
| Duty falls on a public body | 302 |
| Semi-public bearer | 56 |
| No recipient and nothing retained | 43 |

There are 25 distinct `rule_reason` strings in the run — combinations, not a fixed
list — which is the point of not short-circuiting.

The two dominant classes are exactly the two the pipeline was rebuilt to handle: the
**public-body error** the pilot review caught, and the **inherited-obligation error**
that amending acts and explanatory memoranda produce.

---

**Next:** [7. Outputs and run history →](07-outputs-and-run-history.md)
