# 4. Text cleaning

**Module:** `model_eval/data_cleaning/exported_db_data_cleaning/staatsblad_cleaning/main.py`
**Class:** `StaatsbladCleaner`
**Output:** `data/cleaned_law_chunks_temporal.parquet` — 396 rows, 18 columns

---

## 4.1 The problem

`long_text` arrives as **one continuous line**. Newlines were stripped somewhere
upstream, and with them went every structural signal a reader relies on: where an
article starts, where the preamble ends, where the annex begins.

The corpus in numbers: 2,023 → 33,766 characters per document, median 16,962.

Three things follow, and they are why this stage exists:

1. **The model cannot see structure that is not there.** Article boundaries have to be
   reconstructed before the model can cite `Art. 7` as a provision.
2. **Recitals look exactly like obligations.** A Belgian act's preamble is full of
   `Gelet op het advies van de Raad van State` — "having regard to the opinion of the
   Council of State". This records that advice was *received during drafting*. It
   creates nothing. Left unlabelled in the middle of a wall of text, it reads to a
   model like a reporting duty.
3. **Amending acts quote other acts.** Text inside quotation marks is the new content
   of a *different* act. Splitting inside a quoted insert corrupts it.

---

## 4.2 The pipeline

```mermaid
flowchart TD
    RAW["Raw long_text <br/><i>one line, 2k–34k chars, <br/>newlines stripped</i>"]

    N["<b>1. Normalise, losslessly</b> <br/>NFC, drop control chars, <br/>unify quotes, collapse space runs"]
    LD["<b>1b. Detect language</b> <br/>py3langid over nl / fr / de <br/>selects the LangProfile"]
    G["<b>2. Repair glued tokens</b> <br/>missing spaces after punctuation, <br/>titles welded to markers"]
    S["<b>3. Re-inject structure</b> <br/>newline before Art. N, §, HOOFDSTUK, <br/>Afdeling, and 1° enumerations"]
    Q["<b>4. Protect quoted inserts</b> <br/>steps 2–3 apply only outside <br/>quotation marks — never split <br/>amendment text"]
    Z["<b>5. Split into zones</b> <br/>preamble · enacting · signature · annex"]
    B["<b>5b. Rebuild in Justel layout</b> <br/>Titel · Inhoudstafel · Tekst · <br/>Bijlage · Handtekening · Aanhef"]
    T["<b>6a. Triage on title</b> <br/>translation, budget, appointment, <br/>erratum, indexation, treaty"]
    GATE["<b>6b. Quality gate</b> <br/>quote balance · article count · <br/>zone split · body length"]
    OUT["Cleaned record → the LLM <br/><i>llm_text + disposition</i>"]
    FLAG["Review flag travels with the record <br/><i>disposition = gated_unknown</i>"]

    RAW --> N --> LD --> G --> S
    S -.-> Q
    Q --> Z --> B --> T --> GATE
    GATE --> OUT
    GATE -.-> FLAG

    style N fill:#3a2f4a,stroke:#6b5a85,color:#ffffff
    style LD fill:#3a2f4a,stroke:#6b5a85,color:#ffffff
    style G fill:#3a2f4a,stroke:#6b5a85,color:#ffffff
    style S fill:#3a2f4a,stroke:#6b5a85,color:#ffffff
    style Q fill:#3a2f4a,stroke:#6b5a85,color:#ffffff
    style Z fill:#3a2f4a,stroke:#6b5a85,color:#ffffff
    style B fill:#3a2f4a,stroke:#6b5a85,color:#ffffff
    style GATE fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style T fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style FLAG fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style OUT fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

Every step is deterministic. There is no model in this stage.

> **A note on the gate.** An earlier design sketch of this pipeline included a
> near-duplicate detection step at the gate. That is **not implemented** — the gate
> checks quote balance, article count, zone-split success and body length only. No
> deduplication is performed at any stage; `numac` is unique in the corpus by
> construction.

---

## 4.3 Language routing

All language-specific patterns live in `LangProfile` dataclasses. Adding a language
means adding a profile, not editing the pipeline.

```mermaid
flowchart LR
    T["First 2,000 chars"] --> D{"py3langid <br/>restricted to nl / fr / de"}
    D -- nl --> NL["NL profile"]
    D -- fr --> FR["FR profile"]
    D -- de --> DE["DE profile"]
    D -- "unavailable" --> SW["Stopword-count fallback"]
    SW --> NL
    D -- "no match" --> NL

    style NL fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

Each profile carries: article markers, the article-number grammar, reference tails,
enacting-formula markers, signature markers, annex markers, chapter/section markers,
preamble headings, and triage rules.

| | NL | FR | DE |
|---|---|---|---|
| Article markers | `Art.`, `Artikel` | `Art.`, `Article` | `Art.`, `Artikel` |
| Number grammar | `7`, `6.40`, `3/3`, `4bis` | also **`1er`** (French ordinal) | as NL |
| Enacting formula | `BESLUIT :`, `Hebben Wij besloten en besluiten Wij` | `ARRÊTE :`, `Nous avons arrêté et arrêtons` | `beschließt :`, `verordnet :` |
| Signature | `Gegeven te …`, `Van Koningswege` | `Donné à …`, `Par le Roi` | `Gegeben zu …`, `Von Königs wegen` |
| Annex | `BIJLAGE` | `ANNEXE` | `ANLAGE` |
| Chapter / section | `HOOFDSTUK`, `TITEL` / `Afdeling` | `CHAPITRE`, `TITRE` / `Section` | `KAPITEL`, `TITEL` / `Abschnitt` |

The French `article_number` pattern must accept `1er` — *Article 1er* is the standard
French ordinal form, and a pattern that only matches digits misses the first article
of every French act.

The German profile has **no triage rules**. German entries in the Staatsblad are
translations of Dutch or French acts, and the triage signal lives in the original
title.

**Detected languages in the corpus:** `nl` 380, `de` 15, `fr` 1.

> The single French document is worth noting. Belgian federal acts are published in
> both Dutch and French, so a corpus that is 96% Dutch reflects which language version
> the upstream scraper stores, not the composition of Belgian law. French-language
> Walloon and Brussels acts do appear — but as Dutch versions.

---

## 4.4 Step 1 — normalise, losslessly

`normalise()` performs only reversible-in-meaning transformations:

| Operation | Reason |
|---|---|
| Unicode **NFC** normalisation | `é` as one codepoint or as `e` + combining accent must compare equal — the verbatim-quote check in stage 3 depends on it |
| Drop zero-width characters | `U+200B`–`U+200D`, `U+2060`, `U+FEFF` break regex matching invisibly |
| Map exotic spaces to `U+0020` | non-breaking, figure, narrow and thin spaces |
| Unify quotation marks | `" " „ ‟ « »` → `"`; `' ' ‚ ‛` → `'`. **The quote-guard in step 4 splits on `"`, so all quote styles must first become one character.** |
| Strip control characters | except `\n` and `\t` |
| Collapse space runs and blank lines | 2+ spaces → 1; 3+ newlines → 2 |

Nothing is deleted that carries meaning. Casing, punctuation, spelling and accents are
untouched, because the model will later be required to copy spans **character for
character** out of this text.

## 4.5 Step 2 — repair glued tokens

Missing spaces where the upstream extraction welded tokens together:

| Pattern | Example | Repair |
|---|---|---|
| punctuation followed directly by a capital | `bepaald.De minister` | `bepaald. De minister` |
| punctuation followed by an enumeration marker | `voorwaarden:1° de aanvraag` | `voorwaarden: 1° de aanvraag` |
| colon followed by a dash-list | `volgt:- de naam` | `volgt: - de naam` |
| punctuation followed by an opening quote | `luidt:"De werkgever` | `luidt: "De werkgever` |
| lowercase welded to a structural marker | `toepassingHOOFDSTUK II` | newline inserted |
| a preamble heading welded to what follows | `RechtsgrondenDit besluit` | newline after the heading |
| uppercase surname welded to the next title | `DE CROODe minister` | newline inserted |

The lowercase-to-marker rule deliberately has **no quote character in its lookbehind**.
An earlier version included one, and that was what split quoted amendment inserts.

## 4.6 Step 3 — re-inject structure

`inject_structure()` inserts a newline before each structural opening:

```
(?<=[.;:])[ \t]*(?=Art\.\s*\d+(?:[./]\d+)*\s*[.\-–—](?!\d)(?!\s*(?:van|des|der)\b))
```

Three guards are doing real work in that pattern:

- **`(?<=[.;:])` — the article opening must follow sentence punctuation.** This is also
  the quote guard's mechanism: in an amending act, a quotation mark sits between the
  punctuation and the marker, so the lookbehind fails and the quoted insert stays
  intact.
- **`(?!\d)` after the separator** — stops `Art. 5.2` being split at `5.`
- **`(?!\s*(?:van|des|der))`** — the reference-tail guard. `Artikel 5 van het besluit
  van 3 mei 2019` is a *cross-reference*, not a new article. Without this guard every
  citation in the text becomes a false provision boundary.

Also injected: newlines before `HOOFDSTUK`/`TITEL` and `Afdeling`/`Onderafdeling`
followed by a Roman or Arabic numeral, before `§ N`, and before `1°` enumeration items
(which Justel renders on their own lines).

`split_headed_articles()` then handles a case invisible to both earlier rules:

```
HOOFDSTUK I. - Toepassingsgebied Artikel 1. Deze collectieve...
```

The chapter title runs straight into its first article. There is no zero-space weld
(so the glue rule misses it) and no sentence punctuation before `Artikel` (so the
article rule misses it). Annexed collective labour agreements are full of this, and
missing it hides **every article that opens a chapter**.

## 4.7 Step 4 — protect quoted inserts

```python
@staticmethod
def _apply_outside_quotes(text: str, fn) -> str:
    parts = text.split('"')
    for i in range(0, len(parts), 2):   # even indices are outside quotes
        parts[i] = fn(parts[i])
    return '"'.join(parts)
```

Split on `"`, transform only the even-indexed segments, rejoin. Everything inside
quotation marks passes through untouched.

```mermaid
flowchart LR
    A["segment 0 — outside quotes <br/><i>In artikel 3 van het besluit <br/>wordt vervangen door:</i>"]
    B["segment 1 — INSIDE quotes <br/><i>Art. 3. De werkgever bezorgt <br/>jaarlijks een verslag.</i>"]
    C["segment 2 — outside quotes <br/><i>Dit besluit treedt in werking...</i>"]

    A --> B --> C

    A -.-> A2["✅ structure injected"]
    B -.-> B2["🔒 untouched — this is the <br/>new content of ANOTHER act"]
    C -.-> C2["✅ structure injected"]

    style B fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style B2 fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

This matters because most of the corpus amends existing law: **170 of the 246 extracted
acts (69%)** have `act_relation = amends_existing`. Quoted inserts are where those acts
put their substance.

The gate later counts quote characters; an odd count means a quotation was never
closed, the even/odd segmentation is offset, and the document is flagged.

---

## 4.8 Step 5 — zone splitting

Every Belgian act has the same skeleton. The cleaner locates four zones:

```mermaid
flowchart TD
    D["Document"]
    P["<b>Preamble / Aanhef</b> <br/>'FILIP, Koning der Belgen...' <br/>'Gelet op de wet van...' <br/>'Op de voordracht van...' <br/> <br/><i>Recitals. Creates NOTHING.</i>"]
    E["<b>Enacting terms / Tekst</b> <br/>Art. 1, Art. 2, ... <br/> <br/><i>The operative provisions. <br/>Obligations live here.</i>"]
    S["<b>Signature / Handtekening</b> <br/>'Gegeven te Brussel...' <br/>'Van Koningswege...'"]
    A["<b>Annex / Bijlage</b> <br/>forms, tables, annexed CLAs <br/> <br/><i>Can contain real obligations.</i>"]

    D --> P --> E --> S --> A

    style P fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style E fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style A fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
```

The split point is found by a three-tier fallback:

| Priority | Rule | `zone_rule` | Count |
|---|---|---|---|
| 1 | The **enacting formula** — `BESLUIT :`, `ARRÊTE :`, `Hebben Wij besloten…` | `formula` | 145 |
| 2 | The first `Art. 1` / `Article 1er` at line start | `article-1` | 163 |
| 3 | The first `HOOFDSTUK I` / `CHAPITRE I` | `chapter-1` | 14 |
| — | none found → whole document treated as enacting terms, `zone_ok = False` | `none` | 20 |

Two documents get a recursive pre-pass before any of that:

- **`verslag+…`** (41 docs) — a *Verslag aan de Koning* / *Rapport au Roi* is an
  explanatory memorandum published **ahead of** the decree it explains. It is never
  operative text, and it is dense with `informatieverplichting` language describing
  duties created by *other* acts — precisely the inherited-obligation error the pilot
  review kept catching. The splitter finds the decree title that follows it, restarts
  the zone split there, and folds the memorandum into the preamble.
- **`translation+…`** (13 docs) — a German translation of an earlier act, introduced by
  a fixed formula ending in a reference to Malmedy. The splitter skips the
  introduction and re-runs with the German profile.

**Zone-rule distribution across the 396 acts:**

| `zone_rule` | Acts |
|---|---|
| `article-1` | 163 |
| `formula` | 145 |
| `verslag+formula` | 39 |
| `none` | 20 |
| `chapter-1` | 14 |
| `translation+formula` | 9 |
| `translation+article-1` | 4 |
| `verslag+none` | 1 |
| `verslag+article-1` | 1 |

---

## 4.9 Step 5b — rebuilding the document for the model

`build_llm_text()` re-renders the document in **Justel's own section layout**:

```
Titel
10 januari 2025. - Koninklijk besluit tot bepaling van ...

Bron: Federal
Datum: 2025-01-10
Publicatie: 2025-01-24
Nummer: 2025200123
Type: Koninklijk besluit

Inhoudstafel
Art. 1-14

Tekst
Art. 1. ...
Art. 2. ...

Bijlage
...

Handtekening
Gegeven te Brussel, 10 januari 2025 ...

Aanhef
FILIP, Koning der Belgen ...
Gelet op de wet van ...
```

Note the ordering: **`Aanhef` comes last**, after the signature. That is Justel's own
page layout. The scraped `long_text` has already been reordered into reading order, so
this restores the original presentation.

The purpose is to make the preamble **explicitly identifiable to the model**. Under a
labelled `Aanhef` header, a `Gelet op het advies van de Raad van State` is visibly a
recital. Buried in a wall of text it is not. The prompt then instructs, in as many
words: *"Never emit an obligation from the Aanhef section."*

The header block also carries the metadata the model needs for context — issuing
authority, dates, NUMAC, act type — which is why `entity` is classified before
`llm_text` is built.

---

## 4.10 Step 6a — triage on title

Six patterns identify act types that, by their nature, create no new obligation. They
are matched against the **title**, in both Dutch and French regardless of detected
language (the vocabularies do not overlap, so running both is safe and avoids making
triage depend on the language detector being right).

| Code | Matches | Rationale | Rejects? |
|---|---|---|---|
| `translation` | `duitse vertaling`, `traduction allemande` | Translation of an earlier act; creates nothing | ✅ |
| `budget` | `provisioneel krediet`, `algemene uitgavenbegroting`, `octroi d'une dotation` | Intra-government accounting | ✅ |
| `appointment` | `benoeming`, `ontslag`, `nomination`, `renouvellement du mandat` | Affects named individuals only | ✅ |
| `erratum` | `erratum`, `rechtzetting`, `rectificatif` | Correction to an earlier publication | ✅ |
| `indexation` | `indexering`, `koppeling aan de gezondheidsindex`, `adaptation des montants` | Obligation inherited from the parent act | ✅ |
| `treaty` | `houdende instemming met`, `portant assentiment à` | **Deliberately not rejected** | ❌ |

`treaty` is excluded from `TRIAGE_REJECT` because expert review found a genuine
third-party obligation inside a bilateral protocol. It is recorded but does not stop
the document.

**29 of 396 acts** are triaged. Note carefully: since the disposition-gating change,
**triaged acts are still sent to the model.** `disposition = triaged_no_ab` is a
label, not a filter.

## 4.11 Step 6b — the quality gate

Four flags, computed after zone splitting:

| Flag | Condition | What it means |
|---|---|---|
| `unbalanced_quotes` | odd count of `"` | a quotation was never closed; the quote-guard segmentation is offset |
| `no_articles` | zero `^Art.` matches in the body | structure injection failed, or the act genuinely has no articles |
| `zone_split_failed` | `zone_ok == False` | no enacting formula, no `Art. 1`, no `HOOFDSTUK I` |
| `too_short` | body < 500 characters | probably not a full act |

These resolve into `disposition`:

```mermaid
flowchart TD
    A{"triage code in <br/>{translation, budget, appointment, <br/>erratum, indexation}?"}
    B{"any quality flag raised?"}
    T["<b>triaged_no_ab</b> — 29 acts <br/><i>still sent to the model</i>"]
    G["<b>gated_unknown</b> — 102 acts <br/><i>still sent to the model, <br/>flagged for review</i>"]
    OK["<b>to_llm</b> — 265 acts"]

    A -- yes --> T
    A -- no --> B
    B -- yes --> G
    B -- no --> OK

    style OK fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style G fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
    style T fill:#5a3a1a,stroke:#8b5a2a,color:#ffffff
```

### Why disposition no longer gates extraction

This is one of the more important corrections in the project's history. The earlier
version forced `ab = False` for triaged acts and `ab = None` for gated ones. The
result: **the cleaner's regex quality was silently deciding the substantive outcome
for a quarter of the corpus** — 131 of 396 acts, 33%.

Now `run()` sends everything by default and `disposition` travels through as a review
flag. The comment in the code states the principle:

> `disposition` is the cleaner's opinion about parse quality, not a judgement about
> whether the act creates an obligation, and letting it gate the extraction means a
> parser weakness silently becomes a substantive finding.

---

## 4.12 Metadata extraction

### Two dates, deliberately kept separate

| Field | Source | Meaning |
|---|---|---|
| `act_date` | parsed off the **front of the title** — `10 januari 2025. - Koninklijk besluit …` | *afkondigingsdatum*, the date the act was signed |
| `pub_date_iso` | the database column | the date it appeared in the Staatsblad |

They differ by days to weeks and answer different questions: `act_date` is *when
government decided*, `pub_date_iso` is *when the obligation became findable*. The
temporal strata are cut on publication date, but an act is conventionally cited by its
signature date, so both are carried.

`act_date` is taken from the title rather than a date column because **the title
travels with the text and cannot be corrupted by a spreadsheet round-trip** — which is
exactly what happened to the old `pub_date`. `MONTHS` lists Dutch, French and German
month names, in both accented and unaccented spellings, because the source is
inconsistent.

The `__main__` block computes the signature-to-publication lag and **warns on any
negative value**, since an act cannot publish before it is signed; a negative lag means
one of the two dates is wrong.

### Issuing authority

Belgium's federal structure means "who issued this" is a real question with a
non-obvious answer. `classify_entity()` tries three sources in order:

```mermaid
flowchart TD
    A["1. The promulgation formula <br/><i>the text BEFORE the first 'Gelet op'</i>"]
    B["2. The title"]
    C["3. doc_type ∈ {wet, koninklijk besluit, <br/>ministerieel besluit, ...}"]
    U["Unknown"]

    A -- "no match" --> B
    B -- "no match" --> C
    C -- "no match" --> U
    A -- match --> R["entity + level"]
    B -- match --> R
    C -- match --> F["Federal"]

    style A fill:#1f4a3a,stroke:#2f7a5f,color:#ffffff
    style R fill:#1f6f8b,stroke:#0d3d4d,color:#ffffff
```

**Why the promulgation formula and not the whole preamble.** Every act opens by naming
who is enacting it — `Het VLAAMS PARLEMENT heeft aangenomen…`, `De Waalse Regering,
Gelet op…`, `FILIP, Koning der Belgen…`. That claim ends at the first recital.
Everything after `Gelet op` is a citation to **other** legislation, and matching entity
names in there is how a federal act establishing the official German translation of a
law gets filed under the German-speaking Community.

Two ordering constraints in `ENTITY_PATTERNS`:

- **Commissions before communities.** `Franse Gemeenschapscommissie` (COCOF, a Brussels
  body) contains the substring `Franse Gemeenschap` (the French Community). Matching
  the community pattern first misfiles every COCOF act.
- **Both parliament and government forms.** Legislative acts name the parliament,
  executive ones the government. *Decreten* and *ordonnanties* carry only the
  parliament form — which is why **93% of them classified as `Unknown`** before this
  was fixed.

`TITLE_ONLY_PATTERNS` holds patterns that are safe on a title but unsafe on document
text: `Vlaamse Codex`, `Waals Wetboek`, `Vlaamse Gemeenschap`. Acts cite these codes
routinely without being issued by the corresponding authority.

**Results across the 396 acts:**

| Level | Acts | | Entity | Acts |
|---|---|---|---|---|
| federal | 258 | | Federal | 258 |
| region | 121 | | Flanders | 76 |
| unknown | 8 | | Wallonia | 31 |
| community | 7 | | Brussels | 14 |
| commission | 2 | | Unknown | 8 |
| | | | German-speaking Community | 5 |
| | | | French Community | 2 |
| | | | GGC (Brussels) | 1 |
| | | | COCOF (Brussels) | 1 |

### Act form

`classify_act_form()` normalises `doc_type`, with one special case: a title containing
`collectieve arbeidsovereenkomst` or `convention collective` becomes `cao`. Collective
labour agreements are published as annexes to royal decrees, so `doc_type` alone would
file 16 CLAs as ordinary royal decrees.

| `act_form` | Acts | | `act_form` | Acts |
|---|---|---|---|---|
| koninklijk_besluit | 143 | | cao | 16 |
| besluit | 92 | | omzendbrief | 5 |
| wet | 73 | | ordonnantie | 2 |
| ministerieel_besluit | 33 | | reglement / programmawet / verordening | 1 each |
| decreet | 29 | | | |

---

## 4.13 Output

18 columns, one row per act:

| Group | Columns |
|---|---|
| Identity | `numac`, `act_date`, `pub_date_iso`, `url`, `title`, `doc_type` |
| Routing | `lang`, `entity`, `level`, `act_form` |
| Structure | `n_articles`, `zone_rule`, `disposition` |
| **Model input** | **`llm_text`** |
| Zones (for audit) | `preamble`, `enacting`, `annex` |
| Provenance | `raw_text` |

Article counts across the corpus: mean 11.5, median 8, max 98, and **zero for some
documents** — those raise the `no_articles` flag.

---

**Next:** [5. LLM extraction →](05-llm-extraction.md)
