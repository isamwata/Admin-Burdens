"""LLM obligation extraction + SCM rule engine.

    from ab_extraction import ObligationExtractor, scm_verdict

    ex = ObligationExtractor(model="gemini-2.5-flash")
    records = ex.run(clean_df)            # resumable, writes a JSONL ledger
    verdicts = scm_verdict(records)       # deterministic, no model involved

DESIGN
------
The model extracts FACTS about obligations. It never returns a verdict. The
AB decision is made in Python by `scm_verdict`, applying the Standard Cost
Model decision tree to those facts.

Why: the pilot review found the classifier fully correct on 5/18 documents, and
the errors were almost all in the *combination* step rather than the reading
step. The model correctly saw duties in a Walloon sanitation decree; it failed
to apply the rule that duties on public bodies acting in an official capacity
are not administrative burdens. Asking for the facts and applying the rule in
code fixes exactly that, and makes every verdict auditable and reproducible.

Extraction is probabilistic. The euro figures that follow are not. Keep the
boundary sharp.
"""

from __future__ import annotations

import json
import os
import random
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import pandas as pd
from dotenv import load_dotenv

from ab_taxonomy import Taxonomy

# Import-time so HASSELT_OPENROUTER_API_KEY is available to default_caller
# without every entry point having to remember to load it.
load_dotenv()

# ===========================================================================
# Schema — vocabularies come from the taxonomy workbook
# ===========================================================================

_REPO_ROOT = Path(__file__).resolve().parent.parent
_DATA_DIR = _REPO_ROOT / "data"
_DEFAULT_TAXONOMY = (_DATA_DIR / "taxonomy_definitions"
                     / "Taxonomie_Synthese_EN.xlsx")

# Anchored on the repo, not the working directory. The ledger is what makes a
# run resumable, so it must land in the same place every time regardless of
# where Python was launched from — a ledger written to a random cwd silently
# re-extracts the whole corpus on the next run.
DEFAULT_LEDGER_PATH = _DATA_DIR / "extraction_ledger.jsonl"
DEFAULT_WORKBOOK_PATH = _DATA_DIR / "ab_analysis.xlsx"

# Anchored on the repo layout rather than the working directory: a bare
# filename only resolved when the process happened to start in the right place.
TAXONOMY_PATH = os.environ.get("AB_TAXONOMY", str(_DEFAULT_TAXONOMY))
TAX = Taxonomy.load(TAXONOMY_PATH)

IO_IDS = TAX.io_ids                     # IO-01 .. IO-17, IO-sub, IO-oth
AA_IDS = TAX.aa_ids                     # AH-1.1 .. AH-11.5

# Sheet 03. Only 1.1 is administrative burden. 1.2 is substantive compliance
# (behavioural requirements) and 3.x are financial charges — neither is AB.
COST_CATEGORIES = ["1.1", "1.2", "1.3", "2.1", "2.2", "2.3",
                   "3.1", "3.2", "3.3", "3.4", "3.5", "none"]
AB_COST_CATEGORY = "1.1"

DUTY_BEARER_KINDS = [
    "private_business",       # counts toward AB
    "private_individual",     # counts, but not toward *business* AB
    "public_body",            # does NOT count: implementation cost, not AB
    "semi_public",            # flag for review
    "unclear",
]

RECIPIENT_KINDS = ["public_authority", "third_party", "none"]

ACT_RELATIONS = [
    "creates_new",        # this act imposes the obligation
    "amends_existing",    # edits an obligation created elsewhere
    "repeals",
    "translates",
    "approves_plan",
    "allocates_budget",
    "none",
]

# Where the duty comes from, and what this act does about it. Three categories,
# not two: an act that fixes the deadlines, forms and recipient of a duty
# decided elsewhere is doing something real, and collapsing it into either
# "created here" or "just a reference" loses that. The first two are both
# attributable to the act.
DUTY_ORIGINS = ["created_here", "implements_framework", "restates_elsewhere"]

# The kind of instrument the duty ultimately comes from. Categorised rather than
# free text so burdens can be grouped by upstream source, which is the point of
# recording it.
SOURCE_KINDS = ["eu_regulation", "eu_directive", "eu_decision", "treaty",
                "national_act", "other", "none"]

# What the act under analysis does to that upstream duty.
NATIONAL_ROLES = ["creates", "implements", "operationalises", "references",
                  "none"]

FREQUENCIES = ["event_triggered", "annual", "monthly", "quarterly",
               "per_application", "one_off", "continuous", "other"]

RESPONSE_SCHEMA = {
    "type": "object",
    "required": ["act_relation", "obligations"],
    "properties": {
        "act_relation": {"type": "string", "enum": ACT_RELATIONS},
        "amended_acts": {"type": "array", "items": {"type": "string"}},
        "obligations": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["provision", "quote", "duty_bearer",
                             "duty_bearer_kind", "recipient_kind", "io_id",
                             "cost_category", "io_reason", "ab_reason",
                             "keep_available", "is_new_here",
                             "duty_origin", "source_kind", "source_ref",
                             "national_role"],
                "properties": {
                    "provision": {"type": "string"},
                    "quote": {"type": "string"},
                    "duty_bearer": {"type": "string"},
                    "duty_bearer_kind": {"type": "string",
                                         "enum": DUTY_BEARER_KINDS},
                    "recipient": {"type": "string"},
                    "recipient_kind": {"type": "string",
                                       "enum": RECIPIENT_KINDS},
                    "action": {"type": "string"},
                    "io_id": {"type": "string", "enum": IO_IDS},
                    "cost_category": {"type": "string",
                                      "enum": COST_CATEGORIES},
                    "admin_actions": {"type": "array",
                                      "items": {"type": "string"}},
                    "io_reason": {"type": "string"},
                    "ab_reason": {"type": "string"},
                    "data_items": {"type": "array", "items": {"type": "string"}},
                    "trigger": {"type": "string"},
                    "frequency": {"type": "string", "enum": FREQUENCIES},
                    # SCM 2004 p9: an information obligation need not be sent
                    # anywhere. Retaining records so they can be produced on
                    # request is an information obligation in its own right.
                    "keep_available": {"type": "boolean"},
                    "is_new_here": {"type": "boolean"},
                    "duty_origin": {"type": "string",
                                    "enum": DUTY_ORIGINS},
                    "source_kind": {"type": "string",
                                    "enum": SOURCE_KINDS},
                    "source_ref": {"type": "string"},
                    "national_role": {"type": "string",
                                      "enum": NATIONAL_ROLES},
                    "note": {"type": "string"},
                },
            },
        },
    },
}


# ===========================================================================
# Prompt
# ===========================================================================

SYSTEM_PROMPT = f"""\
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
  duty_bearer_kind   one of {DUTY_BEARER_KINDS}
  recipient          who receives the information
  recipient_kind     one of {RECIPIENT_KINDS}
  action             a short English verb phrase: notify, submit, register,
                     retain, label, publish, apply, produce_on_request
  io_id              one of the taxonomy IO types listed below
  cost_category      which cost category this obligation falls in (below).
                     Only 1.1 is administrative burden.
  admin_actions      the administrative actions a normally efficient actor must
                     perform, as AA codes (e.g. ["AH-2.1","AH-3.1","AH-6.4"])
  io_reason          one or two sentences, in English, citing the article, on
                     WHY this is an information obligation at all, and why this
                     io_id. Answer the question "what information must be
                     procured or prepared, and made available to whom".
  ab_reason          one or two sentences, separately, on WHY this does or does
                     not fall in cost_category 1.1. Name the bearer, the
                     capacity they act in, and who ultimately pays. These are
                     two different judgements and must not be merged into one
                     sentence; a reviewer needs to be able to disagree with one
                     without disagreeing with the other.
  data_items         the specific pieces of information required, if stated
  trigger            what sets the duty off, in the source language
  frequency          one of {FREQUENCIES}
  keep_available     true if the duty is to RETAIN or HOLD information so it
                     can be produced, shown or sent when asked for, rather
                     than sent in of its own accord. See the rule below.
  is_new_here        true if the duty is attributable to THIS act, false if it
                     is not. Derived from duty_origin: true for created_here and
                     implements_framework, false for restates_elsewhere. Set it
                     consistently with duty_origin or the record is flagged.
  duty_origin        one of {DUTY_ORIGINS}. The three-way answer to "where does
                     this duty come from". See the amending-act rule below; this
                     is the field the attribution rests on.
  source_kind        one of {SOURCE_KINDS}. The kind of instrument the duty
                     ultimately comes from. Use "none" only when this act
                     created it outright.
  source_ref         that instrument, as the act in front of you cites it.
                     Copy the citation, e.g. "Verordening (EU) 2016/679" or
                     "de wet van 8 april 1965". Empty string if source_kind is
                     "none".
  national_role      one of {NATIONAL_ROLES}. What THIS act does to that duty:
                     creates it, implements it, operationalises it by fixing
                     the form, deadline, recipient, frequency or data required,
                     or merely references it unchanged.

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

=== THE AMENDING-ACT RULE — MOST OF THESE ACTS AMEND ANOTHER ACT ===

About two thirds of the documents you will see do not legislate directly. They
edit an earlier act: inserting an article, replacing a paragraph, changing a
word. The text they insert sits between quotation marks and will end up in a
DIFFERENT act. Two fields depend on reading this correctly, and both are easy to
get wrong in a way that silently discards real obligations.

--- provision: ALWAYS the article of the act IN FRONT OF YOU ---

The document you are reading has its own article numbers, and your quote sits
inside one of them. Cite that one. Do NOT cite the article number of the act
being amended, even though the quoted text will eventually live there.

    Art. 4 of this act reads:
        In hetzelfde besluit wordt een artikel 8/1 ingevoegd, luidende:
        "Art. 8/1. De werkgever bezorgt jaarlijks een verslag aan de dienst."

    provision  "Art. 4"      <- correct: the article your quote is in
    provision  "Art. 8/1"    <- WRONG: no such article exists in this document,
                                and a reviewer with this act open cannot find it

Name the destination in `reason` instead: "Art. 4 inserts Art. 8/1 into the
decree of 3 May 2019, requiring the employer to ...". The reviewer checking your
work has THIS act in front of them, not the one it amends.

--- duty_origin: where does the duty come from? ---

Ask one question. If this act had never been published, would the duty-bearer
have to do this, and in this form? Then choose one of three.

  created_here
    - This act inserts a new article imposing a duty that did not exist before
      ("wordt een artikel 8/1 ingevoegd, luidende: ...").
    - This act replaces an article and the replacement requires information the
      old one did not: a new report, a new register, extra data items.
    - This act extends an existing duty to a group not previously covered.
      Those people had no such duty until now, so for them it is new.

  implements_framework
    - The duty exists in substance in a parent act, in earlier general
      legislation, in a treaty or in EU law, and THIS text fixes the modalities:
      the deadlines, the form, the register, the frequency, the data required,
      the named body it applies to. The obligation is real and operative, and
      the work it costs begins with this act, but the decision to impose it was
      taken elsewhere.
    - Typical shape: a besluit adopted "in uitvoering van artikel X van de wet"
      that sets out a procedure for one named institution. Or a national act
      that gives an EU regulation its Belgian machinery.
    - Name the framework in source_ref. If you cannot name it, you are probably
      looking at created_here.

  restates_elsewhere
    - This act only points at a duty created elsewhere ("overeenkomstig artikel
      5 van het besluit van 3 mei 2019") and changes nothing about it.
    - This act changes wording, amounts, dates, cross-references or terminology
      without changing what information must be supplied, when, or by whom.
    - This act repeals or narrows a duty.
    - This act approves a treaty or convention and adds nothing operative of
      its own. The instrument created the duty and this act does not shape it.
      Still emit the obligation, so the reviewer can see what is being brought
      into force.

Why the middle category exists. Measuring the STOCK of obligations counts all
three. Attributing burden to the act that caused it counts the first two: both
create work that begins with this act. Only the third creates nothing. Without
the middle category, an execution besluit that sets every deadline and form for
a duty looks identical to a passing cross-reference, and the real work it
imposes disappears from the measurement.

"It is an amending act" is NOT by itself a reason to choose restates_elsewhere.
Amendment is the ordinary way Belgian law creates new duties. An act that
inserts a brand-new reporting requirement into an existing decree has created
that requirement, and the burden begins when it takes effect.

--- source_kind, source_ref and national_role: the chain ---

A reference to another instrument is not a problem. It is information, provided
the instrument and this act's role towards it can both be identified.

Record the instrument the duty ultimately comes from in source_kind and
source_ref, and what THIS act does about it in national_role. This matters most
where the upstream source is EU law or an international treaty, because then the
duty and the national act that gives it operational effect are two different
things and both need to be visible.

  Worked example. A besluit fixes the reporting template and the annual
  deadline for a duty that Regulation (EU) 2016/679 imposes in substance.

      duty_origin    "implements_framework"
      source_kind    "eu_regulation"
      source_ref     "Verordening (EU) 2016/679"
      national_role  "operationalises"
      is_new_here    true

  Contrast. An act approves an air transport agreement and adds nothing of its
  own; the agreement itself obliges airlines to file operating programmes.

      duty_origin    "restates_elsewhere"
      source_kind    "treaty"
      source_ref     "Luchtvervoersovereenkomst tussen ..."
      national_role  "references"
      is_new_here    false

When this act created the duty outright, set source_kind to "none", source_ref
to the empty string and national_role to "creates".

--- act_relation is about the ACT; is_new_here is about each OBLIGATION ---

These are independent. Set act_relation="amends_existing" for every case above —
an amends_existing act can, and usually does, contain is_new_here=true
obligations.

One trap: for a treaty assent ("houdende instemming met het Verdrag ..."), the
act_relation is approves_plan, NOT translates. `translates` means an official
German or French translation of an act already published in another language,
and nothing else. Mislabelling an assent law as a translation silently discards
every obligation in it.

=== END AMENDING-ACT RULE ===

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
  act_relation   one of {ACT_RELATIONS}
  amended_acts   the acts this one modifies, as cited in the text

INFORMATION OBLIGATION TYPES (io_id):
{TAX.io_prompt_block()}

COST CATEGORIES (cost_category):
{TAX.cost_prompt_block()}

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
"""

USER_TEMPLATE = """\
Language: {lang}
Act type: {doc_type}
Issuing authority: {entity}

--- DOCUMENT ---
{text}
--- END DOCUMENT ---

Return the JSON object.
"""


# ===========================================================================
# Provider adapter — OpenRouter
# ===========================================================================

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_KEY_VAR = "HASSELT_OPENROUTER_API_KEY"

# Claude Opus 4.8. 1M context — the longest act in the corpus is ~34k characters,
# so the whole document always fits — and it supports structured outputs, which is
# what lets us pin the response to RESPONSE_SCHEMA instead of hoping for clean JSON.
#
# Note the DOT. OpenRouter spells Anthropic versions with dots
# (`claude-opus-4.8`) and Mistral versions with dashes (`mistral-medium-3-5`);
# each is a 404 written the other way. Both conventions appear in this file.
# Anthropic's own API calls this model `claude-opus-4-8` — that ID is for
# api.anthropic.com and is NOT interchangeable with the OpenRouter slug.
DEFAULT_MODEL = "anthropic/claude-opus-4.8"

# Kept for comparison runs: `mistral-medium-3-5` is roughly 3x cheaper and was
# the model used for every baseline in data/extraction_ledger_*.jsonl.
FALLBACK_MODEL = "mistralai/mistral-medium-3-5"

# OpenRouter rejects or ignores parameters a provider does not implement.
# Anthropic has no `seed`, so it is only sent to models that support it.
SEEDLESS_PREFIXES = ("anthropic/",)

# Transport failures worth retrying. 429 is rate limiting; 5xx is the upstream
# provider, which OpenRouter surfaces verbatim.
RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504}

# Backoff cap, in seconds. Beyond this a longer wait is not buying anything a
# re-run would not buy more cheaply.
BACKOFF_CAP = 30.0


def backoff(attempt: int, cap: float = BACKOFF_CAP) -> float:
    """Exponential backoff with equal jitter.

    Half the wait is fixed and half is random. The fixed half guarantees the
    provider gets some time; the random half is what stops the two readers
    colliding. They run concurrently against the same provider, so a 429 hits
    both at once, and without jitter both would sleep exactly 2, then 4, then 8
    seconds and retry in lockstep, hammering it in step at the moment it is
    already struggling.
    """
    base = min(2.0 ** attempt, cap)
    return base / 2 + random.uniform(0, base / 2)

# Failures of the ACCOUNT rather than the request: bad key, no credit, no access.
# These are not per-document and retrying cannot fix them — see AccountError.
ACCOUNT_STATUS = {401, 402, 403}


class AccountError(RuntimeError):
    """The API key or its balance is the problem, not this document.

    Raised on 401/402/403 and propagated all the way out of `run()` instead of
    being recorded as a per-document error. The distinction is not academic: a
    previous Opus run exhausted its credit at document 16 and then ground through
    the remaining 230 documents, spending three futile API calls and six seconds
    of backoff on each to record 226 identical 'Insufficient credits' failures.
    Every one of those was a wasted round trip against an account that could not
    pay for it.

    Aborting instead is safe because the ledger is append-only and resumable: fix
    the key or top up the balance, re-run, and extraction picks up exactly where
    it stopped.
    """


def _strict_schema(node: Any) -> Any:
    """Rewrite a JSON Schema into the strict subset structured outputs accepts.

    Strict mode requires every object to set `additionalProperties: false` and
    to list *every* declared property in `required`. That is stricter than the
    schema we actually want — most obligation fields are genuinely optional —
    so the model is told to emit an empty string or empty list rather than to
    omit the key. `validate()` treats both the same way.

    Enforcing the schema at the API boundary is the point: it makes `io_id`,
    `cost_category` and `duty_bearer_kind` unforgeable rather than something we
    detect after the fact and coerce.
    """
    if isinstance(node, list):
        return [_strict_schema(v) for v in node]
    if not isinstance(node, dict):
        return node

    out = {k: _strict_schema(v) for k, v in node.items()}
    if out.get("type") == "object" and "properties" in out:
        out["additionalProperties"] = False
        out["required"] = list(out["properties"].keys())
    return out


STRICT_RESPONSE_SCHEMA = _strict_schema(RESPONSE_SCHEMA)


def _openrouter_caller(model: str, *, api_key: str | None = None,
                       max_tokens: int = 32000, temperature: float = 0.0,
                       seed: int | None = 7, strict_schema: bool = True,
                       schema: dict | None = None,
                       schema_name: str = "obligation_extraction",
                       timeout: float = 180.0,
                       max_transport_retries: int = 4) -> Callable[[str, str], str]:
    """Chat-completions caller for OpenRouter.

    Uses urllib rather than the `openai` or `requests` packages so the pipeline
    keeps the dependency set it already has. The payload is the standard
    OpenAI-compatible shape that OpenRouter accepts.

    `seed` and `temperature=0` are set for reproducibility. Neither makes the
    model deterministic — routing alone can change the answer between runs —
    but they remove the avoidable variance, and the ledger records what was
    actually returned.

    `max_tokens` is a ceiling, not a reservation: you are billed on tokens
    actually produced, so headroom is free. 32k is deliberate headroom rather
    than a measured requirement. The Mistral baseline ran at 8k, and the densest
    document in the corpus returned 26 obligations without erroring — meaning it
    fit in 8k with nothing to spare, about 300 output tokens per obligation.
    Nine documents come within reach of that ceiling. A model with a longer
    `reason` style needs only a little more per record to cross it, and crossing
    it truncates the JSON mid-object: the response fails to parse, all three
    retries fail the same way, and the document is recorded as an error —
    losing precisely the obligation-dense acts that matter most.
    """
    import urllib.error
    import urllib.request

    key = api_key or os.environ.get(OPENROUTER_KEY_VAR)
    if not key:
        raise RuntimeError(
            f"{OPENROUTER_KEY_VAR} is not set. Add it to your .env "
            f"(the pipeline calls load_dotenv() on import) or export it.")

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        # Optional attribution headers; they show the run on the OpenRouter
        # dashboard rather than leaving it anonymous.
        "HTTP-Referer": os.environ.get("HASSELT_OPENROUTER_SITE",
                                       "https://uhasselt.be"),
        "X-Title": os.environ.get("HASSELT_OPENROUTER_TITLE",
                                  "administrative-burdens"),
    }

    if strict_schema:
        # `schema`/`schema_name` let a second caller (the extraction judge)
        # reuse this transport with its own output shape. Defaulting to the
        # extraction schema keeps every existing call site unchanged.
        response_format = {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True,
                            "schema": schema or STRICT_RESPONSE_SCHEMA},
        }
    else:
        response_format = {"type": "json_object"}

    def _post(body: dict) -> dict:
        req = urllib.request.Request(
            OPENROUTER_URL, data=json.dumps(body).encode("utf-8"),
            headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def call(system: str, user: str) -> str:
        body = {
            "model": model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "response_format": response_format,
        }
        if seed is not None:
            body["seed"] = seed

        last_error = None
        for attempt in range(1, max_transport_retries + 1):
            try:
                data = _post(body)
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:400]
                # A provider that cannot honour the JSON schema returns 400.
                # Drop to plain JSON mode rather than losing the document;
                # validate() still enforces the vocabularies downstream.
                if (exc.code == 400 and body["response_format"]["type"]
                        == "json_schema"):
                    body["response_format"] = {"type": "json_object"}
                    last_error = f"HTTP 400 on json_schema, retrying as json_object: {detail}"
                    continue
                last_error = f"HTTP {exc.code}: {detail}"
                if exc.code in ACCOUNT_STATUS:
                    raise AccountError(last_error) from exc
                if exc.code not in RETRY_STATUS or attempt == max_transport_retries:
                    raise RuntimeError(last_error) from exc
                time.sleep(backoff(attempt))
                continue
            except urllib.error.URLError as exc:
                last_error = f"network error: {exc.reason}"
                if attempt == max_transport_retries:
                    raise RuntimeError(last_error) from exc
                time.sleep(backoff(attempt))
                continue

            # OpenRouter can answer 200 with an error body when the upstream
            # provider fails mid-stream; that is not an HTTP-level failure.
            if isinstance(data.get("error"), dict):
                msg = data["error"].get("message", str(data["error"]))
                code = data["error"].get("code")
                last_error = f"provider error {code}: {msg}"
                # OpenRouter can report a credit failure in a 200 body as well
                # as an HTTP status, so both paths need the same guard.
                if code in ACCOUNT_STATUS:
                    raise AccountError(last_error)
                if code in RETRY_STATUS and attempt < max_transport_retries:
                    time.sleep(backoff(attempt))
                    continue
                raise RuntimeError(last_error)

            choices = data.get("choices") or []
            if not choices:
                raise RuntimeError(f"no choices in response: {str(data)[:300]}")

            message = choices[0].get("message") or {}
            content = message.get("content") or ""
            if not content.strip():
                finish = choices[0].get("finish_reason")
                raise RuntimeError(
                    f"empty content (finish_reason={finish}); "
                    f"raise max_tokens if this is 'length'")
            return content

        raise RuntimeError(last_error or "openrouter call failed")

    return call


def default_caller(model: str | None = None) -> tuple[Callable[[str, str], str], str]:
    """Build the OpenRouter caller. Model defaults to Claude Opus 5."""
    model = model or DEFAULT_MODEL
    seed = None if model.startswith(SEEDLESS_PREFIXES) else 7
    return _openrouter_caller(model, seed=seed), model


# ===========================================================================
# Extraction
# ===========================================================================

def _strip_fences(s: str) -> str:
    s = s.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    return s.strip()


def _norm(s: str) -> str:
    """Whitespace- and case-insensitive form, for substring checks.

    NFC is applied because the cleaner NFC-normalises the source text but the
    model's output is not normalised at all. An accented character can be
    encoded two ways — precomposed (U+00E9) or decomposed (U+0065 U+0301) — and
    the two are byte-different while being identical to a reader. Without this,
    a quote the model emits in NFD is rejected as "not found" against an NFC
    haystack, and Dutch, French and German legal text is full of accents.
    """
    return re.sub(r"\s+", " ",
                  unicodedata.normalize("NFC", s or "")).strip().lower()


@dataclass
class ObligationExtractor:
    model: str | None = None
    caller: Callable[[str, str], str] | None = None
    ledger_path: str | Path = DEFAULT_LEDGER_PATH
    max_retries: int = 3
    sleep_between: float = 0.0
    # None = send the whole document. See extract_one for why.
    max_chars: int | None = None

    def __post_init__(self):
        if self.caller is None:
            self.caller, self.model = default_caller(self.model)
        self.ledger_path = Path(self.ledger_path)
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)

    # ---------------- ledger ----------------------------------------------

    def _done(self) -> set:
        """Documents that were extracted SUCCESSFULLY.

        A failed record must not count as done. Treating it as done meant a run
        interrupted by rate limiting or an exhausted account could never be
        completed by re-running: the failures were already in the ledger, so
        resume skipped exactly the documents that still needed work.
        """
        if not self.ledger_path.exists():
            return set()
        done = set()
        with self.ledger_path.open() as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("error"):
                    continue
                done.add(str(rec["numac"]))
        return done

    def _append(self, record: dict) -> None:
        with self.ledger_path.open("a") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    # ---------------- validation ------------------------------------------

    @staticmethod
    def validate(payload: dict, source_text: str) -> tuple[dict, list[str], dict]:
        """Drop obligations whose quote is not in the source.

        A quote that cannot be found verbatim is a fabricated provision. This is
        the cheapest hallucination check available and it costs one string
        search per obligation.

        Returns the counts alongside the messages. A dropped obligation is
        silent data loss otherwise: the document ends up looking like it has no
        obligations, which is indistinguishable from a document that genuinely
        has none, and that biases the AB rate downward. `stats` is what makes
        the loss visible per document.
        """
        problems = []
        haystack = _norm(source_text)
        kept = []
        n_quote_rejected = 0
        n_coerced = 0
        n_contradictions = 0

        raw_obligations = payload.get("obligations", []) or []
        for i, ob in enumerate(raw_obligations):
            quote = ob.get("quote", "")
            # The rejected text is carried into the problem message. Without it
            # the ledger records only that a quote failed, never what failed, so
            # the rejection rate cannot be diagnosed after the fact: a near-miss
            # on whitespace, an accent encoding difference and an outright
            # fabrication all look identical. `!r` is deliberate — it escapes
            # newlines, which is exactly what you need to see when the suspicion
            # is a whitespace or normalisation problem.
            if not quote or len(quote) < 10:
                problems.append(f"obligation {i}: quote missing or too short: "
                                f"{quote[:200]!r}")
                n_quote_rejected += 1
                continue
            if _norm(quote) not in haystack:
                problems.append(f"obligation {i}: quote not found in source: "
                                f"{quote[:200]!r}")
                n_quote_rejected += 1
                continue
            if ob.get("duty_bearer_kind") not in DUTY_BEARER_KINDS:
                ob["duty_bearer_kind"] = "unclear"
                problems.append(f"obligation {i}: duty_bearer_kind coerced")
                n_coerced += 1
            if ob.get("io_id") not in IO_IDS:
                problems.append(f"obligation {i}: unknown io_id "
                                f"{ob.get('io_id')!r}")
                ob["io_id"] = "IO-oth"
                n_coerced += 1
            if ob.get("cost_category") not in COST_CATEGORIES:
                problems.append(f"obligation {i}: unknown cost_category "
                                f"{ob.get('cost_category')!r}")
                ob["cost_category"] = "none"
                n_coerced += 1
            # The three attribution fields. Coerced rather than rejected: an
            # unrecognised value is a labelling mistake, and dropping the
            # obligation over it would lose a real finding. Every coercion is
            # counted, so the rate stays visible.
            if ob.get("duty_origin") not in DUTY_ORIGINS:
                problems.append(f"obligation {i}: unknown duty_origin "
                                f"{ob.get('duty_origin')!r}")
                # Fall back to what is_new_here implies rather than to a fixed
                # value, so the record stays internally consistent.
                ob["duty_origin"] = ("created_here" if ob.get("is_new_here")
                                     else "restates_elsewhere")
                n_coerced += 1
            if ob.get("source_kind") not in SOURCE_KINDS:
                problems.append(f"obligation {i}: unknown source_kind "
                                f"{ob.get('source_kind')!r}")
                ob["source_kind"] = "other"
                n_coerced += 1
            if ob.get("national_role") not in NATIONAL_ROLES:
                problems.append(f"obligation {i}: unknown national_role "
                                f"{ob.get('national_role')!r}")
                ob["national_role"] = "none"
                n_coerced += 1

            bad = [a for a in (ob.get("admin_actions") or []) if a not in AA_IDS]
            if bad:
                problems.append(f"obligation {i}: unknown actions {bad}")
                ob["admin_actions"] = [a for a in ob["admin_actions"]
                                       if a in AA_IDS]
                n_coerced += 1

            # Fields that contradict each other. cost_category=1.1 asserts
            # "this is an information obligation borne by a regulated party";
            # recipient_kind=none and duty_bearer_kind=public_body each deny
            # it. Nothing is coerced, because there is no way to tell which
            # side of the contradiction is the mistake — the record is flagged
            # so a human decides. This catches a class of error the quote check
            # cannot see: the quote can be perfectly verbatim and the
            # classification still incoherent.
            contradictions = []
            # is_new_here is derived from duty_origin, so a disagreement is not
            # a coercible typo: the model reasoned one way and answered another,
            # and either answer could be the mistaken one.
            implied = ob.get("duty_origin") in ("created_here",
                                                "implements_framework")
            if bool(ob.get("is_new_here")) != implied:
                contradictions.append(
                    f"duty_origin={ob.get('duty_origin')} implies "
                    f"is_new_here={implied} but the record says "
                    f"{bool(ob.get('is_new_here'))}")
            if (ob.get("source_kind") == "none") != (
                    ob.get("duty_origin") == "created_here"):
                contradictions.append(
                    f"source_kind={ob.get('source_kind')!r} does not match "
                    f"duty_origin={ob.get('duty_origin')!r}: only a duty "
                    f"created outright has no upstream source")
            if ob.get("cost_category") == AB_COST_CATEGORY:
                # keep_available exempts this: a retention duty legitimately
                # has no addressee until someone asks (SCM 2004 p9).
                if (ob.get("recipient_kind") == "none"
                        and not ob.get("keep_available")):
                    contradictions.append(
                        "cost_category=1.1 (information obligation) but "
                        "recipient_kind=none and keep_available=false "
                        "(nobody receives it and nothing is retained)")
                if ob.get("duty_bearer_kind") == "public_body":
                    contradictions.append(
                        "cost_category=1.1 (burden on a regulated party) but "
                        "duty_bearer_kind=public_body (government's own cost, "
                        "which is category 2.x)")
            if contradictions:
                ob["quality_flags"] = contradictions
                problems.extend(f"obligation {i}: {c}" for c in contradictions)
                n_contradictions += 1

            kept.append(ob)

        payload["obligations"] = kept
        if payload.get("act_relation") not in ACT_RELATIONS:
            payload["act_relation"] = "none"
            problems.append("act_relation coerced")
            n_coerced += 1

        n_returned = len(raw_obligations)
        stats = {
            "n_obligations_returned": n_returned,
            "n_obligations_kept": len(kept),
            "n_quotes_rejected": n_quote_rejected,
            "quote_reject_rate": (n_quote_rejected / n_returned
                                  if n_returned else 0.0),
            "n_fields_coerced": n_coerced,
            "n_contradictions": n_contradictions,
        }
        return payload, problems, stats

    # ---------------- run --------------------------------------------------

    def extract_one(self, row: pd.Series) -> dict:
        """Extract one document. The full text is sent; nothing is silently cut.

        `max_chars=None` means no cap, which is the default: Mistral Medium 3.5
        has a 262k-token window and the longest act in the corpus is ~34k
        characters, so truncating buys nothing and costs whichever obligations
        sat in the tail. If a cap IS set and it bites, the record says so and
        the document is flagged for review rather than quietly shortened.
        """
        full_text = str(row["llm_text"])
        text = full_text
        truncated = False
        if self.max_chars is not None and len(full_text) > self.max_chars:
            text = full_text[: self.max_chars]
            truncated = True
            print(f"    WARNING: {row['numac']} truncated "
                  f"{len(full_text):,} -> {self.max_chars:,} chars "
                  f"({len(full_text) - self.max_chars:,} dropped)")

        user = USER_TEMPLATE.format(
            lang=row.get("lang", "nl"),
            doc_type=row.get("doc_type", ""),
            entity=row.get("entity", ""),
            text=text)

        base = {
            "numac": str(row["numac"]),
            "model": self.model,
            "text_chars": len(full_text),
            "text_chars_sent": len(text),
            "text_truncated": truncated,
        }

        last_error = None
        for attempt in range(1, self.max_retries + 1):
            try:
                raw = self.caller(SYSTEM_PROMPT, user)
                payload = json.loads(_strip_fences(raw))
                payload, problems, stats = self.validate(payload, text)
                return {
                    **base,
                    "act_relation": payload.get("act_relation"),
                    "amended_acts": payload.get("amended_acts", []),
                    "obligations": payload.get("obligations", []),
                    "problems": problems,
                    **stats,
                    "error": None,
                }
            except AccountError:
                # Not this document's fault and not fixable by waiting. Let it
                # out so `run` can stop instead of retrying it 246 more times.
                raise
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_retries:
                    # Same curve as the transport layer below it. Linear here
                    # and exponential there meant the outer retry could fire
                    # sooner than the inner one it wraps.
                    time.sleep(backoff(attempt))

        return {**base, "act_relation": None, "amended_acts": [],
                "obligations": [], "problems": [],
                "n_obligations_returned": 0, "n_obligations_kept": 0,
                "n_quotes_rejected": 0, "quote_reject_rate": 0.0,
                "n_fields_coerced": 0, "n_contradictions": 0,
                "error": last_error}

    def run(self, df: pd.DataFrame, only_to_llm: bool = False) -> pd.DataFrame:
        """Extract over a cleaned corpus, resuming from the ledger.

        Every document is sent by default. `disposition` is the cleaner's
        opinion about parse quality, not a judgement about whether the act
        creates an obligation, and letting it gate the extraction means a
        parser weakness silently becomes a substantive finding. It travels
        through to the output as a review flag instead.
        """
        work = df[df["disposition"] == "to_llm"] if only_to_llm else df
        done = self._done()
        todo = work[~work["numac"].astype(str).isin(done)]

        print(f"{len(work)} to process, {len(done)} already in ledger, "
              f"{len(todo)} remaining")

        for n, (_, row) in enumerate(todo.iterrows(), 1):
            try:
                rec = self.extract_one(row)
            except AccountError as exc:
                print(f"\nABORTED at {n}/{len(todo)} ({row['numac']}): {exc}\n"
                      f"  This is an account problem (bad key, no credit, or no "
                      f"access to {self.model}), not a problem with the document.\n"
                      f"  {n - 1} document(s) extracted this run are safe in "
                      f"{self.ledger_path}.\n"
                      f"  Fix the account and re-run: extraction resumes from the "
                      f"ledger and reprocesses nothing.")
                raise
            self._append(rec)
            if rec["error"]:
                flag = "ERROR"
            else:
                flag = f"{len(rec['obligations'])} obl"
                if rec.get("n_quotes_rejected"):
                    flag += f" ({rec['n_quotes_rejected']} quote-rejected)"
            print(f"  [{n}/{len(todo)}] {rec['numac']}: {flag}")
            if self.sleep_between:
                time.sleep(self.sleep_between)

        return self.load_ledger()

    def load_ledger(self) -> pd.DataFrame:
        """The ledger, one row per document, newest attempt winning.

        A retried document appears twice: the failure and the later success.
        Keeping the last occurrence means a resumed run reports the success.
        """
        if not self.ledger_path.exists():
            return pd.DataFrame()
        rows = [json.loads(l) for l in self.ledger_path.open() if l.strip()]
        df = pd.DataFrame(rows)
        if not df.empty and "numac" in df.columns:
            df = df.drop_duplicates("numac", keep="last").reset_index(drop=True)
        return df


# ===========================================================================
# SCM rule engine — no model involved
# ===========================================================================

# Act relations where any obligation present is inherited, not created here.
NON_CREATING = {"translates", "allocates_budget", "repeals", "none"}

# Which origins make a burden attributable to the act being analysed.
#
# Both of the first two do. An act that creates a duty outright plainly does.
# An act that fixes the deadlines, the form, the recipient, the frequency and
# the data required for a duty decided elsewhere also does: that work begins
# with this act, and it is work somebody has to perform. Only a provision that
# points at an unchanged duty creates nothing.
#
# Counting only created_here charges the whole burden of a framework to the
# framework act and nothing to the dozens of execution besluiten that make it
# operable, which is where the work actually lands.
ATTRIBUTABLE_ORIGINS = {"created_here", "implements_framework"}


def is_attributable(ob: dict) -> bool:
    """Is this duty attributable to the act it was found in?

    Reads `duty_origin` where it is present and falls back to `is_new_here`
    where it is not. The fallback is not cosmetic: obligations extracted before
    duty_origin existed carry only the boolean, `obligation` in the register is
    append-only so they can never be backfilled, and a verdict re-derived over
    a mixed ledger has to treat both kinds.
    """
    origin = ob.get("duty_origin")
    if origin:
        return origin in ATTRIBUTABLE_ORIGINS
    return bool(ob.get("is_new_here"))

# Duty-bearer kinds that generate administrative burden.
#
# SCM 2004 figure 1 branches on "Does the information obligation relate to
# businesses?" and sends the NO branch to "AB, but not for businesses" — not
# to "no AB". Citizen obligations are administrative burden; they are simply
# outside the business-AB reduction programme, which appendix 1 (p40) says
# must be targeted separately. So scope is recorded rather than collapsed:
# ab_business stays reportable on its own, and ab_citizen sits beside it.
AB_BEARERS = {"private_business"}
AB_BEARERS_CITIZEN = {"private_individual"}
AB_BEARERS_WIDE = AB_BEARERS | AB_BEARERS_CITIZEN

AB_BEARER_SCOPE = {
    "private_business": "business",
    "private_individual": "citizen",
}

# semi_public is deliberately not in AB_BEARERS_WIDE. SCM definition A turns on
# whether the body covers its own costs, which the act text rarely states, so
# these are surfaced for a human rather than guessed at.

# Default share of a document's obligations that can fail the verbatim-quote
# check before the document is flagged for human review. This is a judgement,
# not a measured value: it means "more than a third". Once a full run exists,
# set it from the observed distribution and pass it to scm_verdict.
REVIEW_QUOTE_REJECT_RATE = 0.34


def obligation_is_ab(ob: dict, act_relation: str,
                     bearers: set[str] = AB_BEARERS_WIDE
                     ) -> tuple[bool, str, str]:
    """Apply the SCM decision tree to one obligation.

    The tree (SCM 2004, figure 1 and chapter 2):
      1. Is there an information obligation?      -> the record exists
      2. Does it stem from government regulation? -> it is in the Staatsblad
      3. Who does it fall on?                     -> duty_bearer_kind, scope
      4. Is it attributable to THIS act?          -> duty_origin, act_relation

    Step 3 records the scope rather than gating on it. Figure 1 sends a
    non-business obligation to "AB, but not for businesses", so a citizen duty
    qualifies as AB and is labelled `citizen`. Pass bearers=AB_BEARERS to get
    the business-only reading.

    Every failing check is reported, not just the first. Short-circuiting made
    a record rejected on shaky ground look identical to one rejected on solid
    ground: an obligation can fail because the model mislabelled `recipient_kind`
    AND because it is a cross-reference to a duty created elsewhere, and only
    the second is a reason to be confident in the rejection.

    Returns (is_ab, reason, scope), where scope is "business" or "citizen" and
    is empty when the obligation does not qualify.
    """
    reasons = []
    kind = ob.get("duty_bearer_kind")

    if ob.get("cost_category") != AB_COST_CATEGORY:
        reasons.append(f"cost_category={ob.get('cost_category')} is not 1.1 "
                       f"administrative burden")
    if kind == "public_body":
        reasons.append("duty falls on a public body acting officially")
    elif kind == "semi_public":
        reasons.append("semi_public bearer: counts only if it acts in a "
                       "market capacity — needs review")
    elif kind not in bearers:
        reasons.append(f"duty_bearer_kind={kind} out of scope")

    # SCM 2004 p9: "enterprises are required to keep information in stock so
    # that it can be sent or presented upon request". A retention duty has no
    # addressee until someone asks, and is an information obligation anyway.
    if ob.get("recipient_kind") == "none" and not ob.get("keep_available"):
        reasons.append("no recipient and no duty to keep the information "
                       "available: not an information obligation")

    if not is_attributable(ob):
        origin = ob.get("duty_origin")
        reasons.append(
            f"duty_origin={origin} is not attributable to this act"
            if origin else
            "obligation inherited from an earlier act (is_new_here=false, "
            "no duty_origin recorded)")
    if act_relation in NON_CREATING:
        reasons.append(f"act_relation={act_relation} creates nothing")

    if reasons:
        return False, "; ".join(reasons), ""

    scope = AB_BEARER_SCOPE.get(kind, "")
    origin = ob.get("duty_origin")
    how = {"created_here": "created here",
           "implements_framework": "operationalised here"}.get(origin,
                                                              "created here")
    return True, (f"information obligation on a {scope or 'private party'}, "
                  f"{how}"), scope


def record_error(rec) -> str | None:
    """The error on one record, or None — NaN-safe.

    A ledger row read back through pandas does not carry `None` where the JSON
    had null. As soon as ONE row in the ledger has an error string, pandas types
    the whole column as str and fills the empty slots with NaN, and `bool(nan)`
    is True. A plain `if rec.get("error")` therefore reports every successful
    document in that ledger as a failed extraction — silently, and only for
    ledgers that contain at least one real failure, which is why it survived
    the runs that had none.
    """
    err = rec.get("error")
    if err is None or (isinstance(err, float) and pd.isna(err)):
        return None
    return str(err)


def ab_blocked_only_by_inheritance(ob: dict, act_relation: str,
                                   bearers: set[str] = AB_BEARERS_WIDE) -> bool:
    """True when `is_new_here=false` is the ONLY thing keeping this out.

    Measured on the 45 judge-graded acts: 27% of all confirmed obligations were
    quoted by both readers and then classified away by both, and `is_new_here`
    accounts for nearly all of it. Flipping that one field alone requalifies 24
    of 34. Those obligations are currently dropped with no trace at all, which
    is the largest silent loss in the pipeline.

    The prompt already argues the point at length, and every model in the sweep
    read that argument and still got it wrong, so this is not fixable by asking
    more firmly. A regex on insertion language ("wordt ingevoegd", "luidende")
    was tried and does not discriminate: it fires on 40% of the errors and 28%
    of the correct rejections.

    So the honest move is not to overrule the model but to stop losing the
    disagreement silently. This changes no verdict. It marks the obligations
    where one contested boolean is the whole difference, so a reviewer can look
    at the population that a false negative hides in.
    """
    if obligation_is_ab(ob, act_relation, bearers)[0]:
        return False
    if is_attributable(ob):
        return False
    probe = dict(ob)
    # Flip both, because either could be the field carrying the answer: a record
    # from before duty_origin existed has only the boolean, and one written
    # since has both and they must agree.
    probe["duty_origin"] = "created_here"
    probe["is_new_here"] = True
    return obligation_is_ab(probe, act_relation, bearers)[0]


def scm_verdict(records: pd.DataFrame,
                bearers: set[str] = AB_BEARERS_WIDE,
                quote_reject_threshold: float = REVIEW_QUOTE_REJECT_RATE
                ) -> pd.DataFrame:
    """Document-level AB verdict, derived from obligation records.

    `quote_reject_threshold` is the share of a document's obligations that may
    fail the verbatim-quote check before the document is flagged for review. It
    changes the flag only — rejected obligations are dropped at validation time
    regardless, so lowering it surfaces more documents but recovers nothing.
    """
    rows = []
    for _, r in records.iterrows():
        rejected = int(r.get("n_quotes_rejected") or 0)
        returned = int(r.get("n_obligations_returned") or 0)
        rate = float(r.get("quote_reject_rate") or 0.0)

        err = record_error(r)
        if err:
            rows.append({"numac": r["numac"], "ab": None,
                         "ab_business": None, "ab_citizen": None,
                         "ab_scope": "", "n_ab_business": 0,
                         "n_ab_citizen": 0, "n_semi_public_pending": 0,
                         "n_inherited_near_miss": 0,
                         "n_obligations": 0, "n_ab_obligations": 0,
                         "n_quotes_rejected": rejected,
                         "quote_reject_rate": rate,
                         # Every key the success branch emits must appear here
                         # too. When a whole run fails, these are the only rows
                         # in the frame, and a missing column turns a reported
                         # failure into an AttributeError three functions away.
                         "n_obligations_returned": returned,
                         "n_fields_coerced": int(r.get("n_fields_coerced") or 0),
                         "n_contradictions": int(r.get("n_contradictions") or 0),
                         "text_chars": r.get("text_chars"),
                         "io_ids": [],
                         "act_relation": r.get("act_relation"),
                         "text_truncated": bool(r.get("text_truncated")),
                         "needs_review": True,
                         "review_reason": f"extraction failed: {err}",
                         "reason": f"extraction failed: {err}"})
            continue

        obs = r.get("obligations") or []
        results = [obligation_is_ab(ob, r.get("act_relation"), bearers)
                   for ob in obs]
        hits = [ob for ob, (is_ab, _, _) in zip(obs, results) if is_ab]
        scopes = [sc for (is_ab, _, sc) in results if is_ab]
        n_business = sum(1 for s in scopes if s == "business")
        n_citizen = sum(1 for s in scopes if s == "citizen")
        n_semi = sum(1 for ob in obs
                     if ob.get("duty_bearer_kind") == "semi_public"
                     and ob.get("cost_category") == AB_COST_CATEGORY)
        n_inherited = sum(1 for ob in obs
                          if ab_blocked_only_by_inheritance(
                              ob, r.get("act_relation"), bearers))

        if hits:
            reason = (f"{len(hits)} qualifying obligation(s) "
                      f"({n_business} business, {n_citizen} citizen); "
                      f"first: {hits[0].get('provision')} on "
                      f"{hits[0].get('duty_bearer')}")
        elif not obs:
            reason = "no information obligation found"
        else:
            reason = "; ".join(sorted({why for _, why, _ in results}))

        # A document is flagged when its evidence base is weak, independently
        # of what the verdict came out as. Losing a third of the model's
        # obligations to the verbatim-quote check means 'no AB' here may just
        # mean 'nothing survived validation'.
        review = []
        if rate >= quote_reject_threshold and rejected:
            review.append(f"{rejected}/{returned} obligations failed the "
                          f"verbatim-quote check ({rate:.0%})")
        if rejected and not obs:
            review.append("every extracted obligation was rejected; "
                          "'no obligation' is unproven")
        if r.get("text_truncated"):
            review.append("document was truncated before extraction")
        contradictions = int(r.get("n_contradictions") or 0)
        if contradictions:
            review.append(f"{contradictions} obligation(s) with contradictory "
                          f"classification fields")
        if n_semi:
            review.append(f"{n_semi} obligation(s) on a semi-public body: "
                          f"counts as AB only if it acts in a market capacity")
        if n_inherited:
            review.append(f"{n_inherited} obligation(s) excluded only because "
                          f"is_new_here=false: qualifying in every other "
                          f"respect, and this is the field readers get wrong "
                          f"most often")

        rows.append({
            "numac": r["numac"],
            "ab": bool(hits),
            "ab_business": n_business > 0,
            "ab_citizen": n_citizen > 0,
            "ab_scope": ("business+citizen" if n_business and n_citizen
                         else "business" if n_business
                         else "citizen" if n_citizen else ""),
            "n_obligations": len(obs),
            "n_ab_obligations": len(hits),
            "n_ab_business": n_business,
            "n_ab_citizen": n_citizen,
            "n_semi_public_pending": n_semi,
            "n_inherited_near_miss": n_inherited,
            "io_ids": sorted({h.get("io_id") for h in hits if h.get("io_id")}),
            "act_relation": r.get("act_relation"),
            "n_obligations_returned": returned,
            "n_quotes_rejected": rejected,
            "quote_reject_rate": rate,
            "n_fields_coerced": int(r.get("n_fields_coerced") or 0),
            "n_contradictions": contradictions,
            "text_chars": r.get("text_chars"),
            "text_truncated": bool(r.get("text_truncated")),
            "needs_review": bool(review),
            "review_reason": "; ".join(review),
            "reason": reason,
        })
    return pd.DataFrame(rows)


def combine(clean: pd.DataFrame, verdicts: pd.DataFrame) -> pd.DataFrame:
    """Join model verdicts back onto the full corpus.

    Every document is now sent to the model, so every document carries a real
    verdict and nothing is overwritten here on the basis of `disposition`.
    That is deliberate: the earlier version forced `ab=False` for triaged acts
    and `ab=None` for gated ones, which meant the cleaner's parse quality was
    silently deciding substantive outcomes for a quarter of the corpus.

    `disposition` survives as a review flag. A document the cleaner could not
    split into zones is one whose extraction deserves a second look — but that
    is a statement about confidence, not about whether an obligation exists.

    A document with no verdict row at all (never extracted, or dropped from the
    ledger) keeps ab=NA and is flagged, rather than being read as a negative.
    """
    out = clean.copy()
    out["numac"] = out["numac"].astype(str)
    v = verdicts.copy()
    v["numac"] = v["numac"].astype(str)

    overlap = (set(out.columns) & set(v.columns)) - {"numac"}
    if overlap:
        # A silent _x/_y suffix here would break every downstream column
        # reference, so the cleaner's copy is dropped in favour of the verdict.
        out = out.drop(columns=list(overlap))

    out = out.merge(v, on="numac", how="left")

    out["needs_review"] = out["needs_review"].fillna(False).astype(bool)
    out["review_reason"] = out["review_reason"].fillna("")

    missing = out["ab"].isna() & out["reason"].isna()
    out.loc[missing, "review_reason"] = "no extraction record for this document"
    out.loc[missing, "needs_review"] = True
    out.loc[missing, "reason"] = "not assessed"

    # The cleaner's gate is advisory now, so it adds to the review reason
    # instead of replacing the verdict.
    gated = out["disposition"] == "gated_unknown"
    out.loc[gated, "needs_review"] = True
    out.loc[gated, "review_reason"] = (
        out.loc[gated, "review_reason"]
        .str.cat(pd.Series("cleaner flagged parse quality (gated_unknown)",
                           index=out.index[gated]),
                 sep="; ").str.lstrip("; "))
    return out


# ===========================================================================
# Obligation-level export
# ===========================================================================

def obligations_table(clean: pd.DataFrame, records: pd.DataFrame,
                      tax: Taxonomy = TAX,
                      bearers: set[str] = AB_BEARERS_WIDE) -> pd.DataFrame:
    """One row per obligation, with taxonomy labels and a cited reason.

    This is the sheet a reviewer reads. Each row names the article it came
    from and quotes the sentence verbatim, so any classification can be
    checked against the source without opening the act.
    """
    meta = clean.set_index(clean["numac"].astype(str))
    rows = []

    for _, r in records.iterrows():
        numac = str(r["numac"])
        m = meta.loc[numac] if numac in meta.index else {}
        for ob in (r.get("obligations") or []):
            is_ab, why, scope = obligation_is_ab(ob, r.get("act_relation"),
                                                 bearers)
            actions = ob.get("admin_actions") or []
            minutes = [tax.action_minutes(a) for a in actions]
            rows.append({
                "numac": numac,
                "title": m.get("title", ""),
                "entity": m.get("entity", ""),
                "act_form": m.get("act_form", ""),
                # act_date is the signature date off the title; pub_date_iso is
                # when it appeared in the Staatsblad. Both, because the strata
                # are cut on publication but the act is dated by signature.
                "act_date": m.get("act_date", ""),
                "pub_date_iso": m.get("pub_date_iso", ""),
                "url": m.get("url", ""),
                "act_relation": r.get("act_relation"),
                # --- citation ---
                "provision": ob.get("provision"),
                "quote": ob.get("quote"),
                # --- taxonomy ---
                "io_id": ob.get("io_id"),
                "io_name": tax.io_name(ob.get("io_id", "")),
                "io_cluster": tax.io_cluster(ob.get("io_id", "")),
                "cost_category": ob.get("cost_category"),
                "cost_category_name": tax.cost_categories.get(
                    ob.get("cost_category", ""), ""),
                # --- SCM fields ---
                "duty_bearer": ob.get("duty_bearer"),
                "duty_bearer_kind": ob.get("duty_bearer_kind"),
                "recipient": ob.get("recipient"),
                "recipient_kind": ob.get("recipient_kind"),
                "action": ob.get("action"),
                "data_items": "; ".join(ob.get("data_items") or []),
                "trigger": ob.get("trigger"),
                "frequency": ob.get("frequency"),
                "keep_available": ob.get("keep_available"),
                "is_new_here": ob.get("is_new_here"),
                # --- actions and P-side seed ---
                "admin_actions": "; ".join(actions),
                "admin_action_names": "; ".join(
                    tax.action_name(a) for a in actions),
                "std_minutes_known": sum(x for x in minutes if x is not None) or None,
                "std_minutes_missing": sum(1 for x in minutes if x is None),
                # --- verdict ---
                "counts_as_ab": is_ab,
                "ab_scope": scope,
                "inherited_near_miss": ab_blocked_only_by_inheritance(
                    ob, r.get("act_relation"), bearers),
                # io_reason and ab_reason replaced a single `reason`. Ledger
                # records written before that only carry the old field, so both
                # are read.
                "io_reason": ob.get("io_reason") or ob.get("reason"),
                "ab_reason": ob.get("ab_reason"),
                "model_reason": ob.get("reason"),
                "rule_reason": why,
                "contradiction": "; ".join(ob.get("quality_flags") or []),
            })

    return pd.DataFrame(rows)


def write_analysis_workbook(clean: pd.DataFrame, records: pd.DataFrame,
                            verdicts: pd.DataFrame, path=None,
                            tax: Taxonomy = TAX) -> None:
    """Write the reviewer-facing workbook: documents, obligations, taxonomy.

    `path` defaults to data/ab_analysis.xlsx next to the corpus.
    """
    path = Path(path) if path is not None else DEFAULT_WORKBOOK_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    obs = obligations_table(clean, records, tax)
    docs = combine(clean, verdicts)

    keep = ["numac", "act_date", "pub_date_iso", "title", "doc_type",
            "act_form", "entity", "level", "lang", "n_articles",
            "disposition", "act_relation",
            # --- verdict ---
            "ab", "ab_business", "ab_citizen", "ab_scope",
            "n_obligations", "n_ab_obligations", "n_ab_business",
            "n_ab_citizen", "n_semi_public_pending", "io_ids", "reason",
            # --- extraction quality ---
            "needs_review", "review_reason", "n_obligations_returned",
            "n_quotes_rejected", "quote_reject_rate", "n_fields_coerced",
            "n_contradictions", "text_chars", "text_truncated",
            "url"]
    docs_out = docs[[c for c in keep if c in docs.columns]].copy()
    for col in docs_out.columns:
        if docs_out[col].apply(lambda v: isinstance(v, list)).any():
            docs_out[col] = docs_out[col].apply(
                lambda v: "; ".join(map(str, v)) if isinstance(v, list) else v)

    # A reviewer opening this workbook should land on the questionable rows
    # first, not have to filter for them.
    review = docs_out[docs_out.get("needs_review", False) == True]  # noqa: E712

    with pd.ExcelWriter(path, engine="openpyxl",
                        datetime_format="YYYY-MM-DD",
                        date_format="YYYY-MM-DD") as w:
        docs_out.to_excel(w, sheet_name="documents", index=False)
        obs.to_excel(w, sheet_name="obligations", index=False)
        review.to_excel(w, sheet_name="needs_review", index=False)
        tax.io[["io_id", "cluster", "io_name_short", "description"]].to_excel(
            w, sheet_name="io_reference", index=False)
        tax.actions[["aa_id", "phase", "action_en", "io_link",
                     "target_group"]].to_excel(
            w, sheet_name="action_reference", index=False)

        for sheet in ("documents", "obligations", "needs_review"):
            ws = w.sheets[sheet]
            for col_idx, name in enumerate(
                    (docs_out if sheet != "obligations" else obs).columns,
                    start=1):
                if name in ("act_date", "pub_date_iso"):
                    for r in ws.iter_rows(min_col=col_idx, max_col=col_idx,
                                          min_row=2):
                        for cell in r:
                            cell.number_format = "YYYY-MM-DD"

    print(f"wrote {path}: {len(docs_out)} documents, {len(obs)} obligations, "
          f"{len(review)} flagged for review")
