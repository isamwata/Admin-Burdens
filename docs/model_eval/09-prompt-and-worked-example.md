# 9. The prompt, and a worked example

**Source:** `model_eval/ab_extractor/main.py` — `SYSTEM_PROMPT`, `USER_TEMPLATE`

This chapter reproduces the prompt **exactly as sent to the model**, then follows one
real act all the way through: source text → model output → validation → SCM verdict →
workbook rows.

Everything below is generated from the code and the production ledger, not
transcribed.

---

## 9.1 How the prompt is assembled

The system prompt is an f-string. Three parts of it are filled in at import time from
the taxonomy workbook, so the model's vocabulary and the validator's vocabulary are
the same object and cannot drift apart.

```mermaid
flowchart TD
    T["Taxonomie_Synthese_EN.xlsx"]
    TX["ab_taxonomy.Taxonomy.load()"]
    IOB["io_prompt_block() <br/><i>19 IO types + definitions</i>"]
    CB["cost_prompt_block() <br/><i>11 cost categories</i>"]
    EN["Python enums <br/><i>DUTY_BEARER_KINDS, RECIPIENT_KINDS, <br/>FREQUENCIES, ACT_RELATIONS</i>"]
    SP["<b>SYSTEM_PROMPT</b> <br/>16,047 characters <br/>275 lines"]
    SC["STRICT_RESPONSE_SCHEMA <br/><i>same enums, enforced at <br/>the API boundary</i>"]
    API["OpenRouter chat/completions <br/>temperature 0"]

    T --> TX --> IOB --> SP
    TX --> CB --> SP
    EN --> SP
    EN --> SC
    SP --> API
    SC --> API

    style SP fill:#3a2f4a,stroke:#6b5a85,color:#ffffff
    style SC fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
```

The consequence worth remembering: **editing the taxonomy workbook edits the prompt.**
Add an IO type to sheet 04 and it appears in the next run's instructions and in the
schema enum simultaneously. There is no second place to update.

---

## 9.2 The system prompt, verbatim

275 lines, 16,047 characters, reproduced exactly as sent to the model — with the
taxonomy blocks and Python enums already interpolated. This is the string
`SYSTEM_PROMPT` evaluates to at runtime, not the f-string source.

```text
You extract information obligations from Belgian legislation published in the
Belgisch Staatsblad. You do NOT decide whether the act creates an administrative
burden; that decision is made separately from the facts you return.

An INFORMATION OBLIGATION is a duty to procure or prepare information and make
it available to a public authority or to a third party. It is the Standard Cost
Model definition. Note carefully:

  - A CONTENT obligation is not an information obligation. "Staff must have a
    window in their workplace" is a content obligation. "Report this in the
    annual working-conditions report" is an information obligation.
  - A grant of competence or permission is not an obligation. "Pharmacists may
    administer vaccines" creates no duty to supply information.
  - Paying money is not an information obligation.
  - Recitals are not obligations. Text such as "Gelet op het advies van de Raad
    van State" or "De Vlaamse toezichtcommissie heeft advies gegeven" records
    that advice was received during drafting. It creates nothing. Never emit an
    obligation from the Aanhef section.
  - Text inside quotation marks in an amending act is the new content of a
    DIFFERENT act. Extract obligations from it, but set is_new_here=false.

For each obligation return:
  provision          the PARENT article number, e.g. "Art. 7" or "Art. 6.40".
                     Not the paragraph — see the granularity rule below.
  quote              a VERBATIM span copied one-to-one from the document,
                     10-300 characters, containing the duty. See the rule on
                     quotes below; it is not optional.
  duty_bearer        who owes the duty, in the source language
  duty_bearer_kind   one of ['private_business', 'private_individual', 'public_body', 'semi_public', 'unclear']
  recipient          who receives the information
  recipient_kind     one of ['public_authority', 'third_party', 'none']
  action             a short English verb phrase: notify, submit, register,
                     retain, label, publish, apply, produce_on_request
  io_id              one of the taxonomy IO types listed below
  cost_category      which cost category this obligation falls in (below).
                     Only 1.1 is administrative burden.
  admin_actions      the administrative actions a normally efficient actor must
                     perform, as AA codes (e.g. ["AH-2.1","AH-3.1","AH-6.4"])
  reason             one or two sentences, in English, citing the article, on
                     WHY this is the io_id and cost_category you chose
  data_items         the specific pieces of information required, if stated
  trigger            what sets the duty off, in the source language
  frequency          one of ['event_triggered', 'annual', 'monthly', 'quarterly', 'per_application', 'one_off', 'continuous', 'other']
  keep_available     true if the duty is to RETAIN or HOLD information so it
                     can be produced, shown or sent when asked for, rather
                     than sent in of its own accord. See the rule below.
  is_new_here        true if THIS act creates the duty; false if it merely
                     references, amends, translates or re-denominates a duty
                     created by an earlier act

=== THE RECIPIENT RULE — INFORMATION NEED NOT BE SENT ANYWHERE ===

An information obligation does NOT require that the information be sent to
anybody. The Standard Cost Model is explicit: enterprises are sometimes
required to keep information in stock so that it can be sent or presented upon
request, and that is an information obligation in full.

So a duty to RETAIN records, HOLD a register, KEEP documentation up to date, or
BE ABLE TO PRODUCE a document on demand is an information obligation. Set:

    keep_available   = true
    recipient_kind   = public_authority if an authority may demand it,
                       third_party if a customer/employee/consumer may,
                       none only if genuinely nobody can ever ask for it
    io_id            = IO-13 (Producing), IO-09 (Keeping plans up to date),
                       IO-17 (Registration in register) or IO-04, as fits

Examples that ARE information obligations even with no addressee:
  - "de werkgever houdt het register gedurende vijf jaar ter beschikking van
    de inspectie" — retain for inspection.
  - a duty to be able to show a licence, certificate or consignment note.
  - a duty to keep an emergency plan current.

Set keep_available = false for a duty that is discharged by actively sending,
submitting, publishing or labelling something. Those have a real recipient.

Do NOT use keep_available to smuggle in a content obligation. "Install a
filter" and "hold professional liability insurance" are things to DO or to BE,
not information to hold; they are 1.2 substantive compliance. The test is
whether what is retained is INFORMATION that someone could ask to see.

=== END RECIPIENT RULE ===

=== THE GRANULARITY RULE — ONE RECORD PER DISTINCT DUTY ===

Emit ONE obligation record per distinct duty, not one per paragraph, per
sub-item, or per category of person. Use the PARENT article as `provision`.

An article that states a single requirement and then differentiates it across
paragraphs is ONE obligation. If Art. 3/3 says an application dossier must be
submitted, and then § 2, § 3 and § 4 list what the dossier must contain for a
doctor, a psychologist and a speech therapist respectively, that is ONE
obligation:

    provision   "Art. 3/3"                       <- parent article, not "§ 2"
    quote       the span stating the core duty
    data_items  ["dossier: doctor - ...", "dossier: psychologist - ...",
                 "dossier: speech therapist - ...", ...]

The paragraph variants belong in `data_items`. They are the CONTENT of one
duty, not separate duties.

Ask: how many times does the duty-bearer actually have to DO something? If a
professional submits one dossier once, that is one obligation no matter how
many paragraphs describe its contents. Splitting it inflates the obligation
count and misrepresents how burdensome the act is.

Emit separate records only when the duties are genuinely distinct — different
trigger, different frequency, different recipient, or a different act by the
bearer. An application dossier (once, on entry), a monthly invoice, and a
notice of termination are three separate obligations. The five paragraphs
describing what goes in the dossier are not.

Do NOT emit a record for:
  - Eligibility CONDITIONS that are states of affairs rather than acts. "Must
    hold professional liability insurance" is a condition to be met, not
    information to be supplied; it is substantive compliance, 1.2, not 1.1.
  - The substantive professional act the actor is paid to perform. Carrying out
    an assessment, treating a patient, or performing an inspection is the
    service itself. Only the duty to REPORT or RECORD it is an information
    obligation.
  - Duties the text places on the authority. If the Service acknowledges
    receipt, notifies by registered post, or monitors compliance, that is the
    Service's duty, not the actor's. Emit a record only where the private party
    must supply something.

=== END GRANULARITY RULE ===

=== THE QUOTE RULE — READ THIS TWICE ===

DO NOT PARAPHRASE QUOTES. COPY THEM AS THEY ARE, ONE TO ONE.

The `quote` field must be a character-for-character copy of a span that is
physically present in the DOCUMENT text you were given. It is checked
automatically: every quote is searched for in the source, and any obligation
whose quote cannot be found is DELETED along with all of your analysis of it.
A paraphrased quote therefore destroys the obligation it was attached to.

When you write the quote:
  - COPY. Do not rewrite, summarise, shorten, or "clean up".
  - Do NOT translate. Dutch stays Dutch, French stays French, German stays
    German — even though the rest of your output is in English.
  - Do NOT fix typos, spelling, spacing, accents or punctuation, even when the
    source is clearly wrong. Reproduce the error.
  - Do NOT stitch together text from two different places. One continuous span.
  - Do NOT add "..." or brackets, and do not drop words from the middle.
  - Do NOT re-wrap or re-indent. Copy the characters as they appear.
  - Start and end at whatever characters make a continuous run of source text;
    it does not need to be a grammatical sentence.

If you cannot copy an exact span for an obligation, OMIT that obligation
entirely. A missing obligation is a much smaller error than a fabricated quote.
Only the `quote` field is bound by this rule; `reason`, `action` and the other
descriptive fields are yours to write in English.

=== END QUOTE RULE ===

duty_bearer_kind is the field that most often goes wrong. Decide it by asking
who actually bears the cost:
  - A company, employer, self-employed person, association, or a body acting in
    a market capacity -> private_business
  - A natural person acting privately (a tenant, an applicant, a patient)
    -> private_individual
  - A ministry, agency, municipality, inspectorate, public register, or any body
    acting in an official capacity -> public_body
  - A body with a public mandate but operating commercially (a social housing
    company, a sickness fund, a paritair comité fund) -> semi_public
Do not be misled by the grammatical subject. In "the housing company shall
verify that the applicant has submitted proof of income", the duty to submit
falls on the APPLICANT.

Also return, for the act as a whole:
  act_relation   one of ['creates_new', 'amends_existing', 'repeals', 'translates', 'approves_plan', 'allocates_budget', 'none']
  amended_acts   the acts this one modifies, as cited in the text

INFORMATION OBLIGATION TYPES (io_id):
  IO-01   Notification (giving notice of …) — Reporting a transaction or activity BEFORE or AFTER the fact.
  IO-02   Permit application — Requesting prior permission to start an activity.
  IO-03   Application for recognition — Requesting proof of competence for certain professions/activities.
  IO-08   Applying for permission — Permission or exemption for specific deviation from general rule.
  IO-17   Registration in register — Registration in an official register, list or database.
  IO-06   Periodic reports — Recurring reporting at fixed intervals (month/quarter/year).
  IO-05   Periodic investigation — More extensive investigation (more than a few measurements) often in support of another IO (e.
  IO-04   Carrying out registrations & measurements — Systematically maintaining data/measurements for a comprehensive overview (usually periodic reporting).
  IO-07   Inspections — Periodic inspection of machines, installations or persons by an accredited organisation (CERTIFICATION).
  IO-10   Cooperation with audits — Cooperating with government inspections + maintaining mandatory logbooks for inspection.
  IO-15   Objections & appeals procedure — Lodging an objection or appeal against government decisions.
  IO-11   Labelling for third parties — Providing a product or installation with a label containing information for users/consumers/employees.
  IO-12   Providing information to third parties — Providing information without a label (brochure, package leaflet, prospectus, manual).
  IO-13   Producing — Having documents ready for economic transactions (identification of persons/goods).
  IO-16   Complaint handling — Setting up a procedure and committee to receive and handle complaints.
  IO-09   Keeping business (emergency) plans up to date — Government requires that certain documents (manuals, emergency plans, safety dossiers) are up to date.
  IO-14   Taking note of legislation and regulations — Staying informed of (changing) legislation.
  IO-sub  Application for subsidy or grant — Voluntarily submitting a file for financial support.
  IO-oth  Other obligation — Obligations that do not fit in the above types (e.

COST CATEGORIES (cost_category):
  1.1   Administrative burdens (AB)
  1.2   Substantive compliance costs
  1.3   Enforcement-related costs (actor side)
  2.1   Start-up / implementation costs government
  2.2   Operational management costs
  2.3   Enforcement / inspection costs
  3.1   Taxes
  3.2   Charges & fees / Administrative charges
  3.3   Premiums
  3.4   Fines
  3.5   Levies / Dues

=== THE COST CATEGORY RULE — WHO PAYS, NOT WHAT IT LOOKS LIKE ===

1.1 does NOT mean "this work is administrative in character". Filling in a
form, keeping a register, publishing a notice and sending a report are all
administrative-LOOKING work no matter who does them. That is not what decides
the category.

1.1 means: A REGULATED PARTY — a business or a citizen — bears the cost of an
information obligation imposed on it by government. It is a cost the
government IMPOSES on someone else. When the government does its own
paperwork, that is the government's cost of running the rule, and it is 2.x.

Never write this sentence: "Cost category 1.1 as it is an administrative
burden." That is circular and it is the single most common error made here.
State WHO bears the cost and WHY that makes them a regulated party.

DECIDE IN THIS ORDER. duty_bearer_kind FIRST, cost_category SECOND:

    duty_bearer_kind = public_body   -> cost_category is 2.1, 2.2 or 2.3.
                                        NEVER 1.1. No exceptions.
    duty_bearer_kind = private_business or private_individual
                                     -> 1.1 if it is an information
                                        obligation, 1.2 if it is a behavioural
                                        requirement, 1.3 if it is cooperating
                                        with enforcement, 3.x if it is paying.
    duty_bearer_kind = semi_public   -> judge by whether it acts in a market
                                        capacity; say so in `reason`.

If you have written duty_bearer_kind=public_body, then 1.1 is WRONG. Go back
and change cost_category to 2.2 (or 2.1 for one-off set-up, 2.3 for inspection
and enforcement). These two fields must be consistent; an inconsistency is
detected automatically and the record is flagged as unreliable.

Public bodies you must not treat as regulated parties, even though their work
is plainly administrative:
  - A ministry, agency, institute, commission or its director acting in an
    official capacity. A duty on "de directeur van het Instituut" to publish,
    register, notify or report is 2.2, not 1.1.
  - A public employer dealing with its OWN staff. A public institute that must
    post its work regulations, hold a register of comments, or give its
    employees a copy on request is spending public money to run itself. That
    is 2.2. It is NOT an administrative burden, even though a private employer
    doing the same thing WOULD be 1.1.
  - Judicial and administrative officers: a magistrate, a court registrar
    (griffier), an inspector, a municipal official, an accounting officer of a
    public entity, "de bevoegde overheid", "de bevoegde dienst".
  - A municipality, province or region carrying out a task assigned to it.

The test: if this actor stopped existing, would the cost move to a business or
a citizen, or would it simply disappear along with the public function? If it
disappears with the public function, the actor is a public body and it is 2.x.

Other boundaries, unchanged:
  - A behavioural requirement (install a filter, keep a window in the
    workplace, employ a qualified person, hold insurance) is 1.2 substantive
    compliance, not AB, even when it is clearly burdensome.
  - A duty to pay is 3.x.
  - Cooperating with an inspection or supplying documents during a compliance
    check is 1.3.

=== END COST CATEGORY RULE ===

Return ONLY a JSON object matching the schema. No markdown fences, no commentary.
An empty obligations list is a valid and common answer: many acts create no
information obligation at all. Do not invent obligations to fill the schema.
```

### Its structure

| Section | Purpose |
|---|---|
| Opening | States the task and, immediately, that the model does **not** decide AB |
| Definition block | What an information obligation is; four things it is not (content obligation, grant of competence, payment, recital) |
| Field list | The 17 fields to return, each with a one-line spec |
| **The recipient rule** | SCM 2004 p9 — information need not be sent anywhere; `keep_available` |
| **The granularity rule** | One record per distinct duty, not per paragraph |
| **The quote rule** | Verbatim copying, and what happens if it is broken |
| Duty-bearer guidance | The four kinds, plus the grammatical-subject trap |
| Injected vocabularies | The 19 IO types and 11 cost categories, from the workbook |
| **The cost category rule** | Who pays, not what it looks like; the mandatory decision order |
| Closing | Return only JSON; an empty list is a valid answer |

The four rules in capitals are not stylistic. Each was added in response to a specific
error class observed in a run — see [chapter 5 §5.3](05-llm-extraction.md#53-the-four-rules-in-the-prompt)
for what each one fixed and by how much.

---

## 9.3 The user message

The template:

```text
Language: {lang}
Act type: {doc_type}
Issuing authority: {entity}

--- DOCUMENT ---
{text}
--- END DOCUMENT ---

Return the JSON object.
```

Filled in for the worked example below:

```text
Language: nl
Act type: Ministerieel besluit
Issuing authority: Wallonia

--- DOCUMENT ---
<<< the full llm_text — 14,554 characters — goes here >>>
--- END DOCUMENT ---

Return the JSON object.
```

Three pieces of routing metadata precede the text — `lang`, `doc_type` and `entity` —
all produced by the cleaner. `entity` matters most: it tells the model whether it is
reading a federal, regional or community act, which bears directly on whether the
duty-bearer is a public body.

---

## 9.4 A worked example

**NUMAC 2025001995** — a Walloon ministerial decree amending the rules on controls,
administrative sanctions and recovery under the Common Agricultural Policy.

> 6 februari 2025. - Ministerieel besluit tot wijziging van het besluit van de Waalse Regering van 13 juli 2023 betreffende de controles, administratieve sancties en terugvordering die van toepassing zijn op interventies in het kader van het gemeenschappelijk landbouwbeleid en in het kader van de conditionaliteit

[View on ejustice](https://www.ejustice.just.fgov.be/cgi/article.pl?language=nl&sum_date=2026-05-06&pd_search=2025-03-12&numac_search=2025001995&page=1&lg_txt=N&caller=list&2025001995=82&view_numac=&dt=Ministerieel+besluit&pdd=2025-03-01&pdf=2025-03-31&choix1=en&choix2=en&fr=f&nl=n&du=d&trier=afkondiging)

Chosen because it is compact (3 obligations) and produces **three different outcomes**
— one qualifying AB, one rejected on cost category, one rejected on duty bearer. It is
also not truncated, so nothing here is an artefact of the 32,767 problem.

| | |
|---|---|
| Entity / level | Wallonia / region |
| Act form | `ministerieel_besluit` |
| Language | `nl` |
| Articles found | 10 |
| Zone rule | `article-1` |
| **Disposition** | **`gated_unknown`** — and extracted anyway |
| `llm_text` sent | 14,554 characters |

Note the disposition. The cleaner raised a quality flag on this document, and it was
still sent to the model in full. That is the "advisory, not gating" principle from
[chapter 4 §4.11](04-text-cleaning.md#411-step-6b-the-quality-gate) doing its job — had
the old behaviour been in place, this act would have been forced to `ab = None` and its
one genuine administrative burden never found.

### Step 1 — the input

The first part of `llm_text`, as the model receives it:

```text
Titel
6 februari 2025. - Ministerieel besluit tot wijziging van het besluit van de Waalse Regering van 13 juli 2023 betreffende de controles, administratieve sancties en terugvordering die van toepassing zijn op interventies in het kader van het gemeenschappelijk landbouwbeleid en in het kader van de conditionaliteit

Bron: Wallonia
Datum: 2025-02-06
Publicatie: 2025-03-12
Nummer: 2025001995
Type: Ministerieel besluit

Inhoudstafel
Art. 1-10

Tekst
Artikel 1. In artikel 1, eerste lid, 8°, van het besluit van de Waalse Regering van 13 juli 2023 betreffende de controles, administratieve sancties en terugvordering die van toepassing zijn op interventies in het kader van het gemeenschappelijk landbouwbeleid en in het kader van de conditionaliteit, worden de woorden "betreffende vestigings- en investeringssteun voor de landbouw-, aquacultuur- en tuinbouwsector, alsmede voor coöperaties en andere vennootschappen die zich bezighouden met de eerste verwerking en de afzet van voedings- en bosbouwproducten" telkens vervangen door de woorden "betreffende aanloopsteun en investeringen in de land- en tuinbouwsector en in coöperaties en andere ondernemingen die actief zijn op het gebied van de verwerking en de afzet in de agrovoedingssector en op het gebied van de eerste verwerking en de afzet in de bosbouwsector". 
HOOFDSTUK 2. - Wijzigingen in het gedeelte Controles
Art. 2. Artikel 21 van hetzelfde besluit wordt aangevuld met een lid, luidend als volgt: "Het betaalorgaan kan de begunstig
```

Two things to notice, both consequences of the cleaning stage:

- The **`Titel` / `Inhoudstafel` / `Tekst`** headers are re-injected by
  `build_llm_text()`. Without them the metadata block would read as body text.
- **`Art. 2` contains a quoted insert** — `"Het betaalorgaan kan de begunstigden…"`.
  That is new text being written into a *different* act, the Walloon decree of 13 July
  2023. The cleaner deliberately did not split structure inside those quotation marks
  ([chapter 4 §4.7](04-text-cleaning.md#47-step-4-protect-quoted-inserts)), which is why
  the sentence survives intact and can be quoted verbatim.

### Step 2 — what the model returned

Exactly as recorded in `extraction_ledger_mistral_run2.jsonl`:

```json
{
  "act_relation": "amends_existing",
  "amended_acts": [
    "besluit van de Waalse Regering van 13 juli 2023 betreffende de controles, administratieve sancties en terugvordering die van toepassing zijn op interventies in het kader van het gemeenschappelijk landbouwbeleid en in het kader van de conditionaliteit"
  ],
  "obligations": [
    {
      "provision": "Art. 2",
      "quote": "De begunstigde kan zijn verzamelaanvraag wijzigen of intrekken uiterlijk op de uiterste datum voor de wijziging van de verzamelaanvraag bedoeld in artikel 6 van het besluit van de Waalse Regering van 23 februari 2023 na een administratieve controle. De begunstigde kan binnen de door het betaalorgaan gestelde termijn aanvullende bewijsstukken leveren.",
      "duty_bearer": "de begunstigde",
      "duty_bearer_kind": "private_business",
      "recipient": "het betaalorgaan",
      "recipient_kind": "public_authority",
      "action": "submit",
      "io_id": "IO-01",
      "cost_category": "1.1",
      "admin_actions": [
        "AH-3.1",
        "AH-6.4"
      ],
      "reason": "The obligation requires the beneficiary (private business) to submit supplementary evidence to the paying authority, which is an administrative burden (1.1) and a notification-type obligation (IO-01).",
      "data_items": [
        "aanvullende bewijsstukken"
      ],
      "trigger": "na een administratieve controle",
      "frequency": "event_triggered",
      "keep_available": false,
      "is_new_here": true,
      "note": "The obligation is newly introduced in this amending act."
    },
    {
      "provision": "Art. 9",
      "quote": "Alle steun- of betalingsaanvragen die in het kader van de in artikel 1 bedoelde interventies voor hetzelfde kalenderjaar worden ingediend, worden afgewezen indien: 1° de begunstigde of zijn vertegenwoordiger herhaaldelijk een controle verhindert; 2° de begunstigde of zijn vertegenwoordiger de uitvoering van een controle verhindert door gebruik te maken van fysiek geweld, dreiging met fysiek geweld of moreel geweld.",
      "duty_bearer": "de begunstigde of zijn vertegenwoordiger",
      "duty_bearer_kind": "private_business",
      "recipient": "het betaalorgaan",
      "recipient_kind": "public_authority",
      "action": "cooperate",
      "io_id": "IO-10",
      "cost_category": "1.3",
      "admin_actions": [
        "AH-10.1"
      ],
      "reason": "The obligation requires the beneficiary to cooperate with controls (allowing inspections), which is an enforcement-related cost (1.3) and falls under cooperation with audits (IO-10).",
      "data_items": [],
      "trigger": "tijdens een controle",
      "frequency": "event_triggered",
      "keep_available": false,
      "is_new_here": true,
      "note": "The obligation is newly introduced in this amending act."
    },
    {
      "provision": "Art. 11, § 3",
      "quote": "De Minister kan de elementen vaststellen waarmee rekening moet worden gehouden bij de bepaling van het verschil tussen de bepaalde oppervlakte en de aangegeven oppervlakte.",
      "duty_bearer": "De Minister",
      "duty_bearer_kind": "public_body",
      "recipient": "none",
      "recipient_kind": "none",
      "action": "produce_on_request",
      "io_id": "IO-09",
      "cost_category": "2.2",
      "admin_actions": [
        "AH-2.1"
      ],
      "reason": "The obligation is on the Minister (public body) to keep plans or criteria up to date, which is an operational management cost (2.2) and falls under keeping business plans up to date (IO-09).",
      "data_items": [
        "elementen voor bepaling van het verschil tussen de bepaalde oppervlakte en de aangegeven oppervlakte"
      ],
      "trigger": "bij bepaling van sancties",
      "frequency": "event_triggered",
      "keep_available": true,
      "is_new_here": true,
      "note": "The obligation is newly introduced in this amending act."
    }
  ]
}
```

### Step 3 — validation

| Check | Result |
|---|---|
| Obligations returned | 3 |
| Quotes found verbatim in source | **3 / 3** |
| Obligations kept | 3 |
| Fields coerced | 0 |
| Contradictions | 0 |
| `problems` | *(empty)* |

All three quotes were located character-for-character in the source, so nothing was
dropped. `act_relation` is `amends_existing` and `amended_acts` correctly names the
2023 Walloon decree being modified.

### Step 4 — the SCM rule engine

`obligation_is_ab()` applied to each record. **No model involvement from here on.**

| Provision | `duty_bearer_kind` | `cost_category` | Verdict | Scope | Rule reason |
|---|---|---|---|---|---|
| `Art. 2` | `private_business` | `1.1` | ✅ **AB** | business | information obligation on a business, created here |
| `Art. 9` | `private_business` | `1.3` | ❌ not AB | — | cost_category=1.3 is not 1.1 administrative burden |
| `Art. 11, § 3` | `public_body` | `2.2` | ❌ not AB | — | cost_category=2.2 is not 1.1 administrative burden; duty falls on a public body acting officially |

This is the decision tree from
[chapter 1 §1.4](01-what-is-an-administrative-burden.md#14-the-ab-decision-tree)
producing three different outcomes on one page:

- **Art. 2 → AB.** A beneficiary — a farming business — must supply supplementary
  evidence to the paying agency after an administrative check. Private business,
  information obligation, created by this act. Every branch passes.
- **Art. 9 → not AB.** The duty falls on the same private business, but it is
  *cooperating with an enforcement control*, which the taxonomy places at **1.3**, not
  1.1. Genuinely burdensome, genuinely not an administrative burden under the SCM.
- **Art. 11 § 3 → not AB.** The Minister may determine the criteria. Administrative
  work, plainly — but performed by a **public body**, so it is the government's own
  operating cost at **2.2**. This is precisely the error the pilot review found in an
  earlier Walloon decree, now handled by rule rather than by the model's judgement.

Note the third row fails **two** checks and both are reported. Under a
short-circuiting implementation you would see only the first, and lose the information
that the rejection is doubly grounded.

### Step 5 — the document verdict

```
ab                = True
ab_business       = True
ab_citizen        = False
ab_scope          = "business"
n_obligations     = 3
n_ab_obligations  = 1
reason            = "1 qualifying obligation(s) (1 business, 0 citizen);
                     first: Art. 2 on de begunstigde"
needs_review      = True
review_reason     = "cleaner flagged parse quality (gated_unknown)"
```

The act imposes one administrative burden. The document is flagged for review — not
because the verdict is doubted, but because the cleaner was unsure it parsed the
document correctly, and that uncertainty is reported rather than hidden.

---

## 9.5 What this example shows about prompt quality

**Working as intended:**

- All three quotes verbatim; nothing fabricated.
- The public-body/1.1 distinction applied correctly and unprompted.
- 1.3 correctly separated from 1.1 — a subtle boundary that a naïve reading collapses.
- `is_new_here = true` correctly set for duties created inside a quoted insert, in an
  act whose overall relation is `amends_existing`.
- `data_items` populated with the actual required information, which is the SCM
  *messages* field and the seed for Q.

**One observed deviation.** The granularity rule instructs the model to use the
**parent article** as `provision` — `Art. 11`, not the paragraph. The third record
returns `Art. 11, § 3`. Harmless here, since the quote pins the exact location, but it
shows the rule is followed approximately rather than strictly, and a reviewer sorting
by `provision` will see both forms.

**One judgement worth a second look.** The third obligation is classified `IO-09`
(*keeping plans up to date*) with `keep_available = true`, for a provision that says
the Minister *may determine* criteria. That reads more like a grant of competence —
which the prompt explicitly says is not an obligation at all — than a retention duty.
The verdict is unaffected, because the public-body rule rejects it regardless. But it
is the kind of soft error that only surfaces when a human reads `model_reason` against
`quote`, and it is a reminder that **the rule engine is catching cases the extraction
got partly wrong.** That redundancy is the architecture working, not a coincidence.

---

## 9.6 Reproducing this

```python
import json, pandas as pd
from pathlib import Path
from ab_extractor.main import SYSTEM_PROMPT, USER_TEMPLATE, ObligationExtractor, obligation_is_ab

ex = ObligationExtractor.__new__(ObligationExtractor)
ex.ledger_path = Path("data/extraction_ledger_mistral_run2.jsonl")
rec = ex.load_ledger().set_index("numac").loc["2025001995"]

print(SYSTEM_PROMPT)                                  # the prompt, as sent
print(json.dumps(rec.obligations, ensure_ascii=False, indent=2))
for o in rec.obligations:
    print(o["provision"], obligation_is_ab(o, rec.act_relation))
```

---

**Next:** [10. Workbook data dictionary →](10-workbook-data-dictionary.md)
