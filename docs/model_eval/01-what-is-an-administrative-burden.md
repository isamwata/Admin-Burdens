# 1. What is an administrative burden?

Everything in this pipeline is an attempt to answer one question, act by act, in a way
that can be checked. This chapter defines that question. It is the conceptual
foundation; the remaining chapters are engineering.

The authority for every definition here is:

> **The Standard Cost Model — A framework for defining and quantifying administrative
> burdens for businesses**, International Working Group on Administrative Burdens
> (DK, SE, NO, BE, UK, NL), August 2004. Cited as **SCM 2004**.

---

## 1.1 The definition

> **Administrative burdens are the costs imposed on businesses, when complying with
> information obligations stemming from government regulation.**
>
> — SCM 2004, p8

Four elements have to hold simultaneously. Drop any one and it is not an
administrative burden:

| Element | Meaning | Where the pipeline decides it |
|---|---|---|
| **costs** | A real, objective cost item — labour, outsourcing, materials, overhead | Not yet quantified — see §1.7 |
| **imposed on businesses** | The duty-bearer is a regulated party, not the state | `duty_bearer_kind` |
| **information obligations** | A duty to *supply information*, not to *do* or *be* something | `cost_category`, `io_id` |
| **stemming from government regulation** | Generally binding regulation, or policy regulation | Satisfied by construction — everything in the corpus is published in the Staatsblad |

---

## 1.2 The distinction that carries the whole model

Governments impose two kinds of duty on regulated parties.

A **content obligation** (also *substantive compliance*) requires you to *do* something
or to *be* in some state. A **information obligation** requires you to *procure or
prepare information and make it available*.

SCM 2004's own example (p8) is the cleanest one available:

> Ensuring that staff have a window in their workplace is a **content obligation**;
> reporting this in an annual report on working conditions is an **information
> obligation**.

Only the second produces administrative burden. This holds even when the content
obligation is far more expensive. Installing ventilation to meet an emissions standard
may cost a factory hundreds of thousands of euros and is **not** an administrative
burden; filing the emissions report costs a few hours of an employee's time and
**is** one.

This is the single most common error made when classifying acts by hand, and it is
the error the prompt in [chapter 5](05-llm-extraction.md) spends the most words
guarding against.

### The formal definition of an information obligation

> An information obligation is a duty to procure or prepare information and
> subsequently make it available to either a public authority or a third party. It is
> an obligation businesses cannot decline without coming into conflict with the law.
> Each information obligation consists of a number of required pieces of data — or
> messages — that businesses have to report.
>
> — SCM 2004, p9

Three consequences follow, and all three are implemented:

**(a) The recipient does not have to be the government.** An obligation to a *third
party* — a consumer, an employee, a works council — is equally an information
obligation. SCM 2004 p9 lists label information, instructions for use on medicines,
consignment notes, and the duty to provide an invoice. The pipeline models this as
`recipient_kind ∈ {public_authority, third_party, none}`.

**(b) The information does not have to be sent anywhere.**

> Information obligations do not necessarily imply that enterprises have to send
> information to a public authority and/or a third party. Sometimes enterprises are
> required to keep information in stock so that it can be sent or presented upon
> request.
>
> — SCM 2004, p9

A duty to retain records for five years, to hold a register, to keep an emergency
plan current, or to be able to show a licence on demand is an information obligation
in full. The pipeline carries this as the boolean field `keep_available`, and the rule
engine grants it a specific exemption so that "nobody receives this" does not
disqualify a retention duty.

**(c) Voluntariness is irrelevant.** SCM 2004 p10 is explicit: applying for a subsidy
or a permit is voluntary, but once a business decides to apply it is *legally
compelled* to supply the information, so those costs are AB. This is why permit
applications (`IO-02`) and subsidy applications (`IO-sub`) are in scope.

---

## 1.3 Where AB sits among all the costs of regulation

SCM 2004 Figure 2 (p14) places AB inside the wider cost taxonomy. Administrative
burden is a *leaf*, not the tree:

```mermaid
flowchart TD
    R["Costs of regulation"]
    F["Financial costs <br/><i>a direct obligation to transfer money</i>"]
    C["Compliance costs <br/><i>everything else</i>"]
    R --> F
    R --> C

    F --> F1["taxes"]
    F --> F2["dues and premiums"]
    F --> F3["administrative charges"]
    F --> F4["fines"]

    C --> S["Substantive compliance costs <br/><i>complying with CONTENT obligations: <br/>filters, facilities, equipment</i>"]
    C --> A["<b>ADMINISTRATIVE BURDENS</b> <br/><i>complying with INFORMATION obligations</i>"]

    style A fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style S fill:#e8e8e8,stroke:#999999,color:#000000
    style F fill:#e8e8e8,stroke:#999999,color:#000000
```

Note where the tree puts things people intuitively call "administrative":

- **Paying a fee for a building permit** is an *administrative charge* — a financial
  cost, on the left branch. **Not AB.**
- **Buying the filter** the permit requires is *substantive compliance*. **Not AB.**
- **Assembling and filing the permit application** is AB.

### The cost categories used in this project

The project's own taxonomy workbook (`Taxonomie_Synthese_EN.xlsx`, sheet
`03. Regulatory Burden - Types`) refines Figure 2 into 28 numbered categories. These
are the values the model must choose from in the `cost_category` field:

| Code | Name | AB? |
|---|---|---|
| **1.1** | **Administrative burdens (AB)** | ✅ **the only AB code** |
| 1.1.a–d | time internal / time external / out-of-pocket / investment | breakdown *within* 1.1 |
| 1.2 | Substantive compliance costs | ❌ content obligations |
| 1.2.a–f | implementation, labour, overhead, equipment, material, external services | ❌ |
| 1.3 | Enforcement-related costs (actor side) | ❌ cooperating with an inspection |
| 2.1 | Start-up / implementation costs, government | ❌ the state's own cost |
| 2.2 | Operational management costs, government | ❌ the state's own cost |
| 2.3 | Enforcement / inspection costs, government | ❌ the state's own cost |
| 3.1–3.5 | taxes, charges & fees, premiums, fines, levies | ❌ financial costs |
| 4.1–4.5 | indirect, substitution, transaction, opportunity, market effects | ❌ out of SCM scope |
| 8.1 / 8.2 | actual / perceived regulatory burden | ❌ analytical overlays |

**The 1.x vs 2.x split is about who pays, not about what the work looks like.**
Filing a report is administrative-looking work whether a company or a ministry does
it. If a *ministry* does it, it is the government's own cost of running the rule —
category 2.2 — and it is not an administrative burden. This distinction is
implemented as a hard consistency check; see [chapter 6](06-scm-decision-engine.md).

---

## 1.4 The AB decision tree

SCM 2004 Figure 1 (p12) is the decision procedure. This pipeline implements it
directly, in the function `obligation_is_ab()`.

```mermaid
flowchart TD
    Q1{"1. Is there an <br/>information obligation?"}
    Q2{"2. Does it result from <br/>government-imposed regulation?"}
    Q3{"3. Does the information obligation <br/>relate to businesses?"}
    YES["<b>The costs of complying <br/>constitute AB</b>"]
    NOT_BIZ["<b>AB, but not for businesses</b> <br/><i>real AB — outside the business <br/>reduction programme</i>"]
    NO1["No AB"]
    NO2["No AB"]

    Q1 -- No --> NO1
    Q1 -- Yes --> Q2
    Q2 -- No --> NO2
    Q2 -- Yes --> Q3
    Q3 -- No --> NOT_BIZ
    Q3 -- Yes --> YES

    style YES fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style NOT_BIZ fill:#c98a3a,stroke:#7a4f16,color:#ffffff
    style NO1 fill:#e8e8e8,stroke:#999999,color:#000000
    style NO2 fill:#e8e8e8,stroke:#999999,color:#000000
```

**Read question 3 carefully.** Its "No" branch does *not* say "No AB". It says
**"AB, but not for businesses"**. An information obligation imposed on a private
citizen *is* an administrative burden — it is simply outside the scope of the
business-focused reduction programme the SCM was designed to serve. SCM 2004 p40
confirms this and says such burdens "should not be included in the programme for
reducing AB for businesses, but should be tackled in a broader perspective".

The pipeline therefore **records scope rather than collapsing it**. A citizen
obligation is not discarded; it is labelled `ab_scope = "citizen"` and reported in
its own column alongside `ab_business`. This is why the output workbook carries
`ab`, `ab_business` and `ab_citizen` as three separate columns.

### The same tree, as this project implements it

The pipeline adds a fourth question that Figure 1 does not need but a corpus of
Staatsblad publications very much does: **does *this* act create the obligation, or
is it merely referring to one created elsewhere?** Roughly 60% of the corpus consists
of amending acts, and counting an inherited obligation as new would double-count it.

```mermaid
flowchart TD
    START(["One extracted obligation record"])

    Q1{"cost_category == 1.1? <br/><i>is it an information obligation <br/>borne by a regulated party</i>"}
    Q2{"duty_bearer_kind"}
    Q3{"recipient_kind != none <br/>OR keep_available == true?"}
    Q4{"is_new_here == true <br/>AND act_relation creates something?"}

    AB_B["<b>AB — business</b> <br/>ab_scope = business"]
    AB_C["<b>AB — citizen</b> <br/>ab_scope = citizen"]
    REV["<b>Needs review</b> <br/>semi-public: AB only if it <br/>acts in a market capacity"]
    NO["<b>Not AB</b> <br/><i>reason recorded verbatim</i>"]

    START --> Q1
    Q1 -- "no: 1.2, 1.3, 2.x, 3.x" --> NO
    Q1 -- yes --> Q2
    Q2 -- "public_body" --> NO
    Q2 -- "unclear" --> NO
    Q2 -- "semi_public" --> REV
    Q2 -- "private_business / private_individual" --> Q3
    Q3 -- "no recipient, nothing retained" --> NO
    Q3 -- yes --> Q4
    Q4 -- "inherited / translates / repeals / budget" --> NO
    Q4 -- yes --> AB_B
    Q4 -- yes --> AB_C

    style AB_B fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style AB_C fill:#c98a3a,stroke:#7a4f16,color:#ffffff
    style REV fill:#b8860b,stroke:#6b4e06,color:#ffffff
    style NO fill:#e8e8e8,stroke:#999999,color:#000000
```

Two implementation details that matter for anyone reading the output:

- **Every failing check is reported, not just the first.** The tree does not
  short-circuit. An obligation rejected on one shaky ground looks very different from
  one rejected on four solid grounds, and a reviewer needs to see which they have.
- **`semi_public` is never guessed.** It is routed to a human. Why is §1.6.

---

## 1.5 Who is a "business"?

SCM 2004 p11 offers two definitions and tells you to pick one, because the choice
changes which laws get measured.

> **Definition A:** every sector of the economy, except the public sections of public
> administration, government services, compulsory social insurance, and education.
> The private sections of those exceptions *do* constitute businesses. **The basic
> criterion is whether the organisation covers its own costs. If it does, it is a
> business.**

> **Definition B:** units which produce goods or services for the market, where one
> of the purposes is to generate a profit for the owners, and which are **not owned
> wholly or partly by public authorities**. This omits the public sector, publicly
> owned companies, and non-profit civil organisations such as sports clubs and unions.

**This project uses Definition A**, and models the duty-bearer as one of five kinds:

| `duty_bearer_kind` | Who | Under Definition A |
|---|---|---|
| `private_business` | company, employer, self-employed person, association, or any body acting in a market capacity | **business → AB** |
| `private_individual` | a natural person acting privately — tenant, applicant, patient | citizen → **AB, but not for businesses** |
| `public_body` | ministry, agency, municipality, inspectorate, public register, or any body acting in an official capacity | **not AB** — its cost is category 2.x |
| `semi_public` | public mandate but operating commercially — social housing company, sickness fund, paritair comité fund | **undecidable from the text → flagged** |
| `unclear` | the act does not say | flagged |

### The test the prompt gives the model

> If this actor stopped existing, would the cost move to a business or a citizen, or
> would it simply disappear along with the public function? If it disappears with the
> public function, the actor is a public body and it is 2.x.

And the trap it warns against: **do not be misled by the grammatical subject.** In
*"the housing company shall verify that the applicant has submitted proof of income"*,
the housing company is the subject of the sentence, but the duty to *submit* falls on
the **applicant**.

---

## 1.6 Why `semi_public` is deliberately left undecided

Definition A turns on whether the organisation **covers its own costs**. That is a
fact about the organisation's financing, and Belgian legislative text almost never
states it. A *ziekenfonds*, a social housing company, or a sectoral training fund set
up by a paritair comité may or may not qualify, depending on facts found nowhere in
the act.

The pipeline could guess. It does not. Guessing here produces a number that looks
authoritative and is unfalsifiable. Instead these obligations are excluded from the
AB count and surfaced as `n_semi_public_pending`, with the document flagged
`needs_review`. In the current run this affects **56 obligations across 12
documents** — small enough to resolve by hand, large enough to matter if guessed
wrong in either direction.

---

## 1.7 How AB is quantified: P × Q

The pipeline currently **identifies** administrative burdens. It does not yet
**price** them. This section defines the target, because the extracted fields are
deliberately shaped to feed it.

SCM 2004 (pp19–22) decomposes a regulation as follows:

```mermaid
flowchart LR
    REG["Regulation A"] --> IO1["Information <br/>obligation 1"]
    REG --> IO2["Information <br/>obligation 2"]
    REG --> IOn["Information <br/>obligation n"]

    IO1 --> M1["Messages <br/><i>the required data items</i>"]
    M1 --> AA["Administrative <br/>activities <br/><i>the work performed</i>"]
    AA --> COST["<b>P</b>: Tariff x Time <br/><b>Q</b>: Number x Frequency"]

    style COST fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

The formulas (SCM 2004 pp20–22):

```
  AB  =  P  ×  Q

  P   =  Tariff  ×  Time            cost of performing one administrative activity
  Q   =  Number of businesses  ×  Frequency      times it is performed per year
```

- **Tariff** — internal (gross wage + wage costs + a mark-up for material and
  overhead) or external (the commercial hourly rate of an accountant, lawyer, or
  service bureau).
- **Time** — minutes to perform the activity, ideally from business interviews.
- **Number of businesses** — the size of the target group the regulation applies to.
- **Frequency** — how many times per year the message is delivered.

Worked example from SCM 2004 p21–22: an annual statement drawn up by an external
accountant at €200/hour for 30 hours, plus 2 internal hours at €70, gives
P = €6,140. If 100,000 legal entities must do this once a year, Q = 100,000, and the
total AB of that single obligation is **€614,000,000**.

### The "normally efficient business" assumption

> A normally efficient business is a company within the target group, which handles
> its administrative tasks in a normal way. In other words the enterprise neither
> handles its tasks better nor worse than could be expected.
>
> — SCM 2004, p20

AB is a *standardised* cost, not a survey of what firms actually spend. Similarly,
AB is measured **assuming 100% compliance** (p17) — what the law requires, not what
happens in practice.

### What this pipeline already produces for P × Q

| SCM component | Field extracted | Status |
|---|---|---|
| Information obligation | `io_id`, one of 19 taxonomy types | ✅ done |
| Messages | `data_items` — the specific pieces of information required | ✅ done |
| Administrative activities | `admin_actions` — AA codes from the 47-action taxonomy | ✅ done |
| Time | `std_minutes_known`, summed from the DAV standard-time table | ⚠️ **only 17 of 47 actions have a standard time** |
| Frequency | `frequency` — event-triggered, annual, per-application, … | ✅ done |
| Tariff | sheet `07. Standard Rates` | ⛔ loaded, not applied |
| Number of businesses | target-group size | ⛔ not in the act text; needs an external source |

So the euro figure is not yet computable end to end. The two missing pieces are
target-group sizes and 30 missing standard times. See
[chapter 8](08-limitations-and-next-steps.md).

---

## 1.8 The 19 information-obligation types

SCM 2004 Appendix 2 (pp43–46) states that all information obligations can be
classified into **17 main categories**. The project's taxonomy workbook adopts those
17 and adds two: `IO-sub` for subsidy applications (called out separately in SCM 2004
p41 as measured under a separate procedure) and `IO-oth` as a residual.

| ID | Name | Cluster |
|---|---|---|
| IO-01 | Notification / giving notice of … | A. To the government |
| IO-02 | Permit application | A. To the government |
| IO-03 | Application for recognition | A. To the government |
| IO-04 | Carrying out registrations & measurements | A. To the government / available for inspection |
| IO-05 | Periodic investigation | A. To the government |
| IO-06 | Periodic reports | A. To the government |
| IO-07 | Inspections | A. To the government / third parties |
| IO-08 | Applying for permission or exemption | A. To the government |
| IO-09 | Keeping business (emergency) plans up to date | C. Available for inspection |
| IO-10 | Cooperation with audits | A. To the government |
| IO-11 | Labelling for third parties | B. To third parties |
| IO-12 | Providing information to third parties | B. To third parties |
| IO-13 | Producing (being able to show a document) | B. To third parties / government |
| IO-14 | Taking note of legislation and regulations | D. Internal action |
| IO-15 | Objections & appeals procedure | A. To the government |
| IO-16 | Complaint handling | B. To the public |
| IO-17 | Registration in register | A. To the government |
| IO-sub | Application for subsidy or grant | E. Voluntary application |
| IO-oth | Other obligation | F. Residual category |

Each type maps to a set of **administrative activities** — the 47 `AH-*` codes in
sheet `05. AH - Master`, grouped into 11 phases: Orientation, Data, Completing,
Control, Consultation, Submission, Archiving, Payment, Supervision, Travel, and
Government. These are the units that carry standard times, and therefore the units
that carry P.

Two notes from SCM 2004 Appendix 2 that constrain classification:

- Under *Applying for recognition*: "Any (extra) **training** required to comply does
  **not** count as AB." Obtaining a diploma is substantive compliance.
- Under *Carrying out inspections*: inspections of **machines and equipment** produce
  AB; **examinations of people** for jobs or training do not (SCM 2004 p41).

---

## 1.9 The origin decision tree — categories A, B, C

SCM 2004 chapter 6 (pp37–39) provides a *second*, independent decision tree. It does
not ask whether something is AB; it asks **where the obligation came from**, which
determines whether a national ministry can actually reduce it.

```mermaid
flowchart TD
    Q1{"1. Is the information obligation <br/>solely a result of national policy?"}
    CATC1["<b>Category C</b> <br/>purely national — fully <br/>within national control"]
    Q2{"2. Does the EU/international instrument <br/>specify HOW the obligation must be met?"}
    CATA1["<b>Category A</b> <br/>content AND method set <br/>internationally — limited influence"]
    Q34{"3 / 4. Has the national government ADDED to <br/>or EXPANDED the international obligation? <br/><i>extra data, higher frequency, wider target group, <br/>greater accuracy</i>"}
    SPLIT["5a. The <b>national</b> part <br/>is classified Category C"]
    Q5B{"5b. Are the means of implementation <br/>stipulated in the international part?"}
    CATA2["<b>Category A</b>"]
    CATB1["<b>Category B</b>"]
    Q67["6. Arises from EU directives but <br/>implementation not stipulated internationally <br/><i>either / or</i> <br/>7. Imposed nationally to make EU law <br/>implementable or enforceable"]
    CATB2["<b>Category B</b> <br/>international origin, <br/>national implementation"]

    Q1 -- Yes --> CATC1
    Q1 -- No --> Q2
    Q2 -- Yes --> CATA1
    Q2 -- No --> Q34
    Q34 -- Yes --> SPLIT
    SPLIT --> Q5B
    Q5B -- Yes --> CATA2
    Q5B -- No --> CATB1
    Q34 -- No --> Q67
    Q67 --> CATB2

    style CATC1 fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
    style CATA1 fill:#7a7a7a,stroke:#3d3d3d,color:#ffffff
    style CATA2 fill:#7a7a7a,stroke:#3d3d3d,color:#ffffff
    style CATB1 fill:#c98a3a,stroke:#7a4f16,color:#ffffff
    style CATB2 fill:#c98a3a,stroke:#7a4f16,color:#ffffff
```

| Category | Origin | Room to reduce |
|---|---|---|
| **A** | Both the required information *and* the method are set at EU/international level | Little — only via international negotiation |
| **B** | Requirement is international, **implementation is national** | Real — the ministry controls the how |
| **C** | Purely national legislation | Full — amendable without consulting anyone |

SCM 2004 stresses (p37) that this classification "makes no normative statements
regarding the (un)desirability or (im)possibility of reducing the administrative
burdens" — it identifies whose sphere of influence a burden falls in, nothing more.

**This tree is not yet implemented.** The pipeline captures the raw material for it —
`act_relation`, `amended_acts`, and the model is asked to identify what an act
amends — but no A/B/C label is produced. It is the most natural next extension: the
Staatsblad text of a Belgian implementing act usually cites the directive it
transposes, which is exactly the signal question 1 needs.

---

## 1.10 Glossary

| Term | Meaning |
|---|---|
| **AB** | Administrative burden. Cost to a regulated party of complying with an information obligation imposed by government regulation. |
| **Information obligation (IO)** | A duty to procure or prepare information and make it available to a public authority or third party. The unit AB is measured on. |
| **Content obligation** | A duty to do or be something. Produces *substantive compliance costs*, never AB. |
| **Substantive compliance cost** | Cost of complying with a content obligation. Cost category 1.2. |
| **Financial cost** | A direct obligation to transfer money — taxes, fees, fines, premiums. Cost category 3.x. Never AB. |
| **Administrative activity (AA / AH)** | One unit of work performed to discharge an information obligation. 47 are defined, in 11 phases. Carries the standard time. |
| **Message** | A required piece of data within an information obligation. Field `data_items`. |
| **P** | Cost of one administrative activity = Tariff × Time. |
| **Q** | Number of businesses × Frequency per year. |
| **Normally efficient business** | The standardisation benchmark — a firm that handles its admin neither better nor worse than expected. |
| **Duty bearer** | Who owes the duty. Decides business / citizen / public-body scope. |
| **Staatsblad** | *Belgisch Staatsblad* / *Moniteur belge*, the Belgian official journal. The corpus source. |
| **NUMAC** | The unique publication identifier of a Staatsblad act. The primary key throughout. |
| **Aanhef** | The preamble/recitals of a Belgian act — the `Gelet op …` citations. Creates no obligations. |
| **Verslag aan de Koning** | Explanatory memorandum published ahead of a royal decree. Never operative text. |
| **CAO** | *Collectieve arbeidsovereenkomst* — a collective labour agreement, published in the Staatsblad and rendered binding by royal decree. |
| **Justel** | The consolidated-legislation database the scraped text layout follows. |
| **DAV** | The standard-time source behind sheet `06. AH - Duration`. |
| **Disposition** | The cleaner's opinion of parse quality: `to_llm`, `gated_unknown`, or `triaged_no_ab`. Advisory only. |
| **Ledger** | The append-only JSONL file recording every extraction attempt. Makes runs resumable and auditable. |

---

**Next:** [2. Pipeline architecture →](02-pipeline-architecture.md)
