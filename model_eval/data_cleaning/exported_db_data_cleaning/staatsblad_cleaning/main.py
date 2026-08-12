"""Staatsblad corpus cleaning, language-routed.

Single entry point:

    from staatsblad_cleaning import StaatsbladCleaner
    clean = StaatsbladCleaner().process("ab_classified_reviewed_v2.xlsx")

Pipeline per document:
    normalise -> detect language -> repair glue -> re-inject structure
    (outside quotes) -> split zones -> triage on title -> quality gate

All language-specific patterns live in LANG_PROFILES. Adding a language means
adding a profile, not editing the pipeline.

Returns a lean DataFrame: identity, routing metadata, the text to send to the
model, and the disposition that says whether to send it.
"""

from __future__ import annotations

import re
import unicodedata
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

EXCEL_CELL_CHAR_LIMIT = 32767

try:
    import py3langid as langid
    langid.set_languages(["nl", "fr", "de"])
    _HAS_LANGID = True
except ImportError:  # fall back to stopword counting
    _HAS_LANGID = False


# ===========================================================================
# Language profiles
# ===========================================================================

@dataclass
class LangProfile:
    code: str
    article_markers: list[str]
    article_number: str
    ref_tails: list[str]
    enact_markers: list[str]
    sign_markers: list[str]
    annex_markers: list[str]
    chapter_markers: list[str]
    section_markers: list[str]
    headings: list[str]
    triage_rules: list[tuple[str, str, str]]

    @property
    def marker_alt(self) -> str:
        return "(?:" + "|".join(self.article_markers) + ")"

    @property
    def ref_tail_alt(self) -> str:
        return "(?:" + "|".join(self.ref_tails) + r")\b"


NL = LangProfile(
    code="nl",
    article_markers=[r"Art\.", r"Artikel"],
    article_number=r"\d+(?:[./]\d+)*(?:bis|ter|quater)?",
    ref_tails=["van", "des", "der"],
    enact_markers=[
        r"BESLUIT\s*:", r"besluit\s*:",
        r"Hebben\s+Wij\s+besloten\s+en\s+besluiten\s+Wij\s*:?",
        r"Wij\s+hebben\s+besloten\s+en\s+Wij\s+besluiten\s*:?",
        r"verordent\s*:",
    ],
    sign_markers=[r"Gegeven\s+te\s+\w+", r"Van\s+Koningswege"],
    annex_markers=[r"(?m)^\s*(?:BIJLAGE|Bijlage)\b",
                   r"(?<=[.\s])(?:BIJLAGE|Bijlage)(?=\s+[A-ZÀ-Ö])"],
    chapter_markers=[r"HOOFDSTUK", r"TITEL"],
    section_markers=[r"Afdeling", r"Onderafdeling"],
    headings=[
        "Rechtsgronden", "Rechtsgrond", "Vormvereisten", "Vormvereiste",
        "Initiatiefnemers", "Initiatiefnemer", "Juridisch Kader",
        "Motivering", "Verantwoording", "Aanleiding", "Toelichting",
    ],
    triage_rules=[
        ("translation",
         r"duitse\s+vertaling|franse\s+vertaling|nederlandse\s+vertaling|"
         r"vertaling\s+van\s+uittreksels",
         "Translation of an earlier act; no new obligation created."),
        ("budget",
         r"verdeling\s+van\s+het\s+provisioneel\s+krediet|provisionele?\s+krediet|"
         r"algemene\s+uitgavenbegroting|aanpassing\s+van\s+de\s+begroting|"
         r"bijkomende\s+financiering|"
         r"houdende\s+toekenning\s+van\s+een\s+(?:dotatie|toelage|subsidie)",
         "Budgetary allocation; intra-government accounting."),
        ("appointment",
         r"\bbenoeming(?:en)?\b|\bontslag\b|\baanwijzing\s+van\b|\bbenoemd\b|"
         r"hernieuwing\s+van\s+het\s+mandaat|samenstelling\s+van\s+de",
         "Appointment or mandate; affects named individuals only."),
        ("erratum",
         r"\berratum\b|\brechtzetting\b|\baddendum\b",
         "Correction to an earlier publication."),
        ("indexation",
         r"indexering|koppeling\s+aan\s+de\s+gezondheidsindex|"
         r"aanpassing\s+van\s+de\s+bedragen",
         "Indexation only; obligation inherited from the parent act."),
        ("treaty",
         r"houdende\s+instemming\s+met",
         "Treaty assent; REVIEW, not auto-reject."),
    ],
)

FR = LangProfile(
    code="fr",
    article_markers=[r"Art\.", r"Article"],
    # 'Article 1er' is the French ordinal form and must be matched.
    article_number=r"\d+(?:er|re)?(?:[./]\d+)*(?:bis|ter|quater)?",
    ref_tails=["du", "de", "des", "de la"],
    enact_markers=[
        r"ARR[ÊE]TE\s*:", r"arr[êe]te\s*:", r"ordonne\s*:", r"D[ÉE]CR[ÈE]TE\s*:",
        r"Nous\s+avons\s+arr[êe]t[ée]\s+et\s+arr[êe]tons\s*:?",
    ],
    sign_markers=[r"Donn[ée]\s+[àa]\s+\w+", r"Par\s+le\s+Roi"],
    annex_markers=[r"(?m)^\s*(?:ANNEXE|Annexe)\b",
                   r"(?<=[.\s])(?:ANNEXE|Annexe)(?=\s+[A-ZÀ-Ö])"],
    chapter_markers=[r"CHAPITRE", r"TITRE"],
    section_markers=[r"Section", r"Sous-section"],
    headings=[
        "Fondements juridiques", "Formalités", "Initiateur", "Motivation",
        "Justification",
    ],
    triage_rules=[
        ("translation",
         r"traduction\s+allemande|traduction\s+n(?:é|e)erlandaise|"
         r"traduction\s+fran(?:ç|c)aise",
         "Translation of an earlier act; no new obligation created."),
        ("budget",
         r"r(?:é|e)partition\s+du\s+cr(?:é|e)dit\s+provisionnel|"
         r"cr(?:é|e)dit\s+provisionnel|budget\s+g(?:é|e)n(?:é|e)ral\s+des\s+d(?:é|e)penses|"
         r"ajustement\s+du\s+budget|octroi\s+d'une\s+(?:dotation|subvention)",
         "Budgetary allocation; intra-government accounting."),
        ("appointment",
         r"\bnomination\b|\bd(?:é|e)mission\b|\bd(?:é|e)signation\b|"
         r"renouvellement\s+du\s+mandat|composition\s+de\s+la",
         "Appointment or mandate; affects named individuals only."),
        ("erratum",
         r"\berratum\b|\brectificatif\b|\baddendum\b",
         "Correction to an earlier publication."),
        ("indexation",
         r"indexation|liaison\s+(?:a|à)\s+l'indice|adaptation\s+des\s+montants",
         "Indexation only; obligation inherited from the parent act."),
        ("treaty",
         r"portant\s+assentiment\s+(?:a|à)",
         "Treaty assent; REVIEW, not auto-reject."),
    ],
)

DE = LangProfile(
    code="de",
    article_markers=[r"Art\.", r"Artikel"],
    article_number=r"\d+(?:[./]\d+)*(?:bis|ter|quater)?",
    ref_tails=["des", "der", "vom", "von"],
    enact_markers=[
        r"beschlie(?:ss|ß)t\s*:",
        r"(?:Die\s+Abgeordnetenkammer|Die\s+Kammer)[^:]{0,150}sanktionieren\s+es\s*:",
        r"verordnet\s*:",
    ],
    sign_markers=[r"Gegeben\s+zu\s+\w+", r"Von\s+K(?:ö|o)nigs\s+wegen"],
    annex_markers=[r"(?m)^\s*(?:ANLAGE|Anlage)\b",
                   r"(?<=[.\s])(?:ANLAGE|Anlage)(?=\s+[A-ZÀ-Ö])"],
    chapter_markers=[r"KAPITEL", r"TITEL"],
    section_markers=[r"Abschnitt", r"Unterabschnitt"],
    headings=["Rechtsgrundlagen", "Formvorschriften", "Begründung"],
    # German entries in the Staatsblad are translations; the Dutch/French title
    # carries the triage signal, so no German-specific rules are needed.
    triage_rules=[],
)

LANG_PROFILES = {"nl": NL, "fr": FR, "de": DE}

# Applied to every title regardless of detected language. Marker vocabularies do
# not overlap across NL/FR, so running both is safe and avoids making triage
# depend on the language detector being right.
ALL_TRIAGE_RULES = NL.triage_rules + FR.triage_rules

# Triage codes that stop a document. 'treaty' is deliberately absent: expert
# review found a genuine third-party obligation inside a bilateral protocol.
TRIAGE_REJECT = {"translation", "budget", "appointment", "erratum", "indexation"}

# An explanatory memorandum published ahead of the decree it accompanies. It is
# never operative text, and it is dense with `informatieverplichting` language
# describing duties created by *other* acts — exactly the inherited-obligation
# error the pilot review kept catching. Strip it into the preamble.
REPORT_INTRO = r"(?:VERSLAG\s+AAN\s+DE\s+KONING|RAPPORT\s+AU\s+ROI)"

TRANSLATION_INTRO = (
    r"De hierna volgende tekst is de (?:officieuze\s+)?Duitse vertaling.*?"
    r"(?:Malmedy|Malm(?:é|e)dy)\s*\."
    r"|Le texte qui suit constitue la traduction.*?(?:Malmedy|Malm(?:é|e)dy)\s*\."
)


# ===========================================================================
# Cleaner
# ===========================================================================

QUOTE_MAP = {
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
    "\u00ab": '"', "\u00bb": '"',
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
}
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"), None)
LOW = r"a-zà-öø-ÿ"

STOPWORDS = {
    "nl": r"\b(?:van|het|een|wordt|worden|artikel|besluit|die|met|voor)\b",
    "fr": r"\b(?:la|le|les|du|est|sont|article|arr[êe]t[ée]|qui|pour)\b",
    "de": r"\b(?:der|die|das|und|wird|werden|Artikel|Gesetz|f(?:ü|u)r)\b",
}

# The promulgation formula ends at the first recital. Everything after it is
# `Gelet op ...` citations to OTHER legislation, and matching entity names in
# there is how a federal act establishing the official German translation of a
# law gets filed under the German-speaking Community.
PROMULGATOR_CUT = re.compile(
    r"\b(gelet\s+op|gezien\s+|vu\s+l|vu\s+la|vu\s+le|vu\s+les|aufgrund|"
    r"op\s+voorstel|sur\s+la\s+proposition)", re.I)

# Matched against the promulgation formula first, then against the title.
# The commission patterns must precede the community ones: "Franse
# Gemeenschapscommissie" contains "Franse Gemeenschap".
ENTITY_PATTERNS = [
    (r"vlaamse\s+gemeenschapscommissie", "VGC (Brussels)", "commission"),
    (r"franse\s+gemeenschapscommissie|commission\s+communautaire\s+fran[çc]aise",
     "COCOF (Brussels)", "commission"),
    (r"gemeenschappelijke\s+gemeenschapscommissie|commission\s+communautaire\s+commune"
     r"|verenigd\s+college", "GGC (Brussels)", "commission"),
    # Legislative acts name the parliament, executive ones the government.
    # Decreten and ordonnanties carry only the parliament form, which is why
    # 93% of them classified as Unknown before this.
    (r"vlaams(?:e)?\s+parlement|vlaamse\s+regering|vlaamse\s+minister",
     "Flanders", "region"),
    (r"waals(?:e)?\s+parlement|waalse\s+regering|gouvernement\s+wallon"
     r"|parlement\s+wallon", "Wallonia", "region"),
    (r"brussels(?:e)?\s+hoofdstedelijk(?:e)?\s+(?:parlement|regering)"
     r"|gouvernement\s+de\s+la\s+r[ée]gion\s+de\s+bruxelles"
     r"|parlement\s+de\s+la\s+r[ée]gion\s+de\s+bruxelles"
     r"|brussels\s+hoofdstedelijk\s+gewest", "Brussels", "region"),
    (r"duitstalige\s+gemeenschap|deutschsprachige\s+gemeinschaft",
     "German-speaking Community", "community"),
    (r"franse\s+gemeenschap|communaut[ée]\s+fran[çc]aise", "French Community",
     "community"),
    (r"koning\s+der\s+belgen|roi\s+des\s+belges|k[öo]nig\s+der\s+belgier"
     r"|kamer\s+van\s+volksvertegenwoordigers|chambre\s+des\s+repr[ée]sentants",
     "Federal", "federal"),
]

# Safe on a title, unsafe on document text: these name a code or a community
# that acts routinely cite without being issued by it.
TITLE_ONLY_PATTERNS = [
    (r"vlaamse\s+codex", "Flanders", "region"),
    (r"waals\s+wetboek", "Wallonia", "region"),
    (r"vlaamse\s+gemeenschap", "Flemish Community", "community"),
]
FEDERAL_FORMS = {"wet", "koninklijk besluit", "ministerieel besluit",
                 "loi", "arrêté royal", "arrêté ministériel"}

# Month names as they appear at the front of a Staatsblad title, in all three
# publication languages. Accented and unaccented spellings are both listed
# because the source is inconsistent about them.
MONTHS = {
    # Dutch
    "januari": 1, "februari": 2, "maart": 3, "april": 4, "mei": 5, "juni": 6,
    "juli": 7, "augustus": 8, "september": 9, "oktober": 10, "november": 11,
    "december": 12,
    # French
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "août": 8, "aout": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12,
    # German
    "januar": 1, "februar": 2, "märz": 3, "maerz": 3, "august": 8,
    "dezember": 12,
}

# '10 januari 2025. - Koninklijk besluit ...'. The separator between day and
# month is loose because some titles use '10. januari' (German ordinal style).
TITLE_DATE_RE = re.compile(r"\s*(\d{1,2})[.\s]+([A-Za-zÀ-ÿ]+)\.?\s+(\d{4})")


class StaatsbladCleaner:
    """Clean and route Staatsblad publications for downstream LLM extraction."""

    OUTPUT_COLS = [
        "numac", "act_date", "pub_date_iso", "url", "title", "doc_type",
        "lang", "entity", "level", "act_form",
        "n_articles", "zone_rule", "disposition", "llm_text",
        "preamble", "enacting", "annex", "raw_text",
    ]

    def __init__(self, min_body_chars: int = 500, keep_cols: list[str] | None = None,
                 include_preamble: bool = False):
        self.min_body_chars = min_body_chars
        self.keep_cols = keep_cols or []
        self.include_preamble = include_preamble

    # ---------------- 01. normalise ----------------------------------------

    @staticmethod
    def normalise(text) -> str:
        if not isinstance(text, str):
            return ""
        text = unicodedata.normalize("NFC", text)
        text = text.translate(ZERO_WIDTH)
        text = re.sub(r"[\u00a0\u2007\u202f\u2009\u2002\u2003]", " ", text)
        for src, dst in QUOTE_MAP.items():
            text = text.replace(src, dst)
        text = "".join(c for c in text
                       if c in "\n\t" or unicodedata.category(c) != "Cc")
        text = text.replace("\t", " ")
        text = re.sub(r"[ ]{2,}", " ", text)
        text = re.sub(r" *\n *", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()

    # ---------------- dates -------------------------------------------------

    @staticmethod
    def as_id(value) -> str:
        """Render an identifier as text, without a float's '.0' tail.

        A numac read from a column that pandas typed as float arrives as
        2024206098.0; str() would carry that into the output.
        """
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return ""
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value).strip()

    @staticmethod
    def parse_title_date(title) -> pd.Timestamp:
        """Read the act's date off the front of its own title.

        Every Staatsblad title opens with the date the act was signed:

            '10 januari 2025. - Koninklijk besluit tot bepaling van ...'

        This is the *afkondigingsdatum* (date of signature), not the date the
        act appeared in the Staatsblad — the two differ by days to weeks. It is
        taken from the title rather than from a date column because the title
        travels with the text and cannot be corrupted by a spreadsheet
        round-trip, which is exactly what happened to the old `pub_date`.

        Returns NaT when no leading date is present.
        """
        m = TITLE_DATE_RE.match(str(title or ""))
        if not m:
            return pd.NaT
        day, month, year = m.group(1), m.group(2).lower(), m.group(3)
        month_num = MONTHS.get(month)
        if month_num is None:
            return pd.NaT
        try:
            return pd.Timestamp(year=int(year), month=month_num, day=int(day))
        except ValueError:  # e.g. '31 februari'
            return pd.NaT

    @staticmethod
    def parse_pub_date(value) -> pd.Timestamp:
        """Parse the Staatsblad publication date, repairing Excel damage.

        This is the date the act appeared in the Belgisch Staatsblad, which is
        days to weeks after the `act_date` carried in the title. Both are kept
        because they answer different questions: `act_date` is when government
        decided, `pub_date_iso` is when the obligation became findable. The
        temporal strata in the export are cut on this column.

        Read from a .parquet the value is already a date and passes through. An
        .xlsx round-trip is the risk: it turns a date into a serial number
        (45663) which naive parsing reads as 1970-01-01 plus 45663 *seconds*.
        Values in the plausible serial range are converted from the Excel epoch
        instead — anything from 1954 to 2064, which brackets the corpus.
        """
        if value is None or value is pd.NaT:
            return pd.NaT
        if isinstance(value, (int, float)):
            if pd.isna(value):
                return pd.NaT
            if 20000 < float(value) < 60000:
                return pd.Timestamp("1899-12-30") + pd.Timedelta(days=float(value))
        ts = pd.to_datetime(value, errors="coerce")
        if isinstance(ts, pd.Timestamp) and ts.tz is not None:
            ts = ts.tz_localize(None)
        return ts

    # ---------------- language ---------------------------------------------

    @staticmethod
    def detect_lang(text: str, window: int = 2000) -> tuple[str, float]:
        head = (text or "")[:window]
        if len(head.strip()) < 20:
            return ("unknown", 0.0)
        if _HAS_LANGID:
            lang, score = langid.classify(head)
            return (lang, round(float(score), 3))
        scores = {k: len(re.findall(p, head, flags=re.I))
                  for k, p in STOPWORDS.items()}
        total = sum(scores.values()) or 1
        best = max(scores, key=scores.get)
        return (best, round(scores[best] / total, 3))

    # ---------------- 02. glue repair --------------------------------------

    def repair_glue(self, text: str, p: LangProfile) -> str:
        rules = [
            rf'(?<=[{LOW}0-9°"\')])([.,;:])(?=[A-ZÀ-Ö])',
            r'(?<=[.,;:"])(?=\d+°)',
            r"(?<=:)(?=-\s*[A-ZÀ-Ö])",
            r'(?<=[.,;:])(?=")',
        ]
        repls = [r"\1 ", " ", " ", " "]
        for pat, rep in zip(rules, repls):
            text = re.sub(pat, rep, text)

        # Title welded to the next structural marker. No quote in the lookbehind:
        # that was what split quoted amendment inserts.
        markers = "|".join(p.article_markers + p.chapter_markers + p.section_markers)
        text = re.sub(rf"(?<=[{LOW}])(?=(?:{markers})\s*\d)", "\n", text)

        for h in p.headings:
            text = re.sub(rf"\b{re.escape(h)}(?=[A-ZÀ-Ö])", h + "\n", text)

        # Signature block: UPPERCASE surname welded to the next title.
        text = re.sub(
            r"(?<=[A-ZÀ-Ö]{3})(?=(?:De|Der|Die|Le|La|Van)\s+[A-Za-zà-ÿ])",
            "\n", text)
        return text

    # ---------------- 03/04. structure, quote-guarded -----------------------

    def inject_structure(self, text: str, p: LangProfile) -> str:
        chap = "|".join(p.chapter_markers)
        sect = "|".join(p.section_markers)
        patterns = [
            rf"(?<!\n)(?=(?:{chap})\s+[IVXLC0-9])",
            rf"(?<!\n)(?=(?:{sect})\s+[IVXLC0-9])",
            # Article openings follow sentence punctuation. A quote between the
            # punctuation and the marker blocks the match, which is what keeps
            # quoted amendment inserts intact.
            rf"(?<=[.;:])[ \t]*(?={p.marker_alt}\s*{p.article_number}"
            rf"\s*[.\-–—](?!\d)\s*(?!{p.ref_tail_alt}))",
            r"(?<=[.;])[ \t]*(?=§\s*\d)",
            # Justel renders each enumeration item on its own line.
            r"(?<=[;:])[ \t]*(?=\d+°(?:\s*/\s*\d+)?\s)",
        ]
        for pat in patterns:
            text = re.sub(pat, "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return re.sub(r"\n +", "\n", text)

    def split_headed_articles(self, text: str, p: LangProfile) -> str:
        """Split a chapter/section title that runs into its first article.

        'HOOFDSTUK I. - Toepassingsgebied Artikel 1. Deze collectieve...' is
        invisible to both earlier rules: glue->marker needs zero space between
        title and marker, and the article rule needs sentence punctuation before
        it. Annexed CLAs are full of this pattern, and missing it hides every
        article that opens a chapter.
        """
        heads = "|".join(p.chapter_markers + p.section_markers)
        pattern = re.compile(
            rf"(?m)^((?:{heads})\b.*?)[ \t]+"
            rf"(?={p.marker_alt}\s*{p.article_number}\s*[.\-\u2013\u2014])")
        return pattern.sub(r"\1\n", text)

    @staticmethod
    def _apply_outside_quotes(text: str, fn) -> str:
        parts = text.split('"')
        for i in range(0, len(parts), 2):
            parts[i] = fn(parts[i])
        return '"'.join(parts)

    # ---------------- 05. zones --------------------------------------------

    @staticmethod
    def _find_first(text, patterns, start=0):
        best = None
        for pat in patterns:
            m = re.search(pat, text[start:])
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), m.end())
        return None if best is None else (best[0] + start, best[1] + start)

    def split_zones(self, text: str, p: LangProfile, _depth: int = 0) -> dict:
        if _depth == 0:
            tr = re.search(TRANSLATION_INTRO, text, flags=re.S)
            if tr:
                inner = self.split_zones(text[tr.end():], DE, _depth=1)
                inner["zone_rule"] = "translation+" + inner["zone_rule"]
                return inner

        # A Verslag aan de Koning precedes the decree it explains. Restart the
        # zone split at the decree title that follows it.
        if _depth == 0 and re.match(rf"\s*{REPORT_INTRO}", text):
            m = re.search(
                r"(?m)\d{1,2}\s+\w+\s+\d{4}\s*\.\s*-\s*(?:Koninklijk besluit"
                r"|Ministerieel besluit|Wet|Besluit|Arr[êe]t[ée])", text)
            if m and m.start() > 0:
                inner = self.split_zones(text[m.start():], p, _depth=1)
                inner["preamble"] = (text[:m.start()].strip() + "\n"
                                     + inner.get("preamble", "")).strip()
                inner["zone_rule"] = "verslag+" + inner["zone_rule"]
                return inner

        chap = "|".join(p.chapter_markers)
        first_article = rf"(?m)^(?:{p.marker_alt})\s*1(?:er)?\s*[.\-–—]"
        first_chapter = rf"(?m)^\s*(?:{chap})\s+[IVXLC0-9]"

        enact = self._find_first(text, p.enact_markers)
        art1 = re.search(first_article, text)
        chap1 = re.search(first_chapter, text)

        if enact:
            start, rule = enact[1], "formula"
        elif art1:
            start, rule = art1.start(), "article-1"
        elif chap1:
            start, rule = chap1.start(), "chapter-1"
        else:
            return dict(preamble="", enacting=text, signature="", annex="",
                        zone_rule="none", zone_ok=False)

        annex = self._find_first(text, p.annex_markers, start=start)
        annex_start = annex[0] if annex else len(text)
        sign = self._find_first(text, p.sign_markers, start=start)
        body_end = sign[0] if sign and sign[0] < annex_start else annex_start

        return dict(
            preamble=text[:start].strip(),
            enacting=text[start:body_end].strip(),
            signature=(text[body_end:annex_start].strip()
                       if sign and sign[0] < annex_start else ""),
            annex=text[annex_start:].strip() if annex else "",
            zone_rule=rule,
            zone_ok=True,
        )

    # ---------------- 05b. assemble the model-facing document ---------------

    def build_llm_text(self, row: dict, zones: dict, full_text: str) -> str:
        """Render the document in Justel's own section structure.

        Justel presents an act as: Titel (with publication metadata),
        Inhoudstafel, Tekst, Handtekening, Aanhef. Note that the Aanhef
        (preamble) comes last on the page, after the signature — the scraped
        long_text has already been reordered into reading order, so we restore
        Justel's layout here.

        Section headers make the preamble explicitly identifiable, which matters
        because `Gelet op ...` recitals read like reporting obligations but
        impose none.
        """
        def as_day(value):
            return value.date() if pd.notna(value) else "onbekend"

        meta = [
            f"Bron: {row.get('entity')}",
            f"Datum: {as_day(row.get('act_date'))}",
            f"Publicatie: {as_day(row.get('pub_date_iso'))}",
            f"Nummer: {row.get('numac')}",
            f"Type: {row.get('doc_type')}",
        ]

        parts = ["Titel", str(row.get("title") or "").strip(), "", *meta]

        n = row.get("n_articles") or 0
        if n:
            parts += ["", "Inhoudstafel", f"Art. 1-{n}"]

        parts += ["", "Tekst", zones.get("enacting", "").strip()]

        if zones.get("annex"):
            parts += ["", "Bijlage", zones["annex"].strip()]

        if zones.get("signature"):
            parts += ["", "Handtekening", zones["signature"].strip()]

        if zones.get("preamble"):
            parts += ["", "Aanhef", zones["preamble"].strip()]

        return "\n".join(parts).strip()

    # ---------------- 06. triage -------------------------------------------

    @staticmethod
    def triage(title: str) -> tuple[str, str]:
        t = (title or "").lower()
        for code, pattern, note in ALL_TRIAGE_RULES:
            if re.search(pattern, t):
                return code, note
        return "none", ""

    @staticmethod
    def promulgator(preamble: str, body: str = "") -> str:
        """The enacting authority's own words, before the first recital.

        Every Staatsblad act opens by naming who is enacting it:

            'Het VLAAMS PARLEMENT heeft aangenomen en Wij, REGERING, ...'
            'De Waalse Regering, Gelet op ...'
            'FILIP, Koning der Belgen, Aan allen die nu zijn ...'

        Taking the span before the first `Gelet op` isolates that claim from
        the citations that follow it. Falls back to the body when the zone
        splitter found no preamble, which happens for errata and circulars.
        """
        text = str(preamble or "").strip() or str(body or "").strip()
        text = re.sub(r"\s+", " ", text)[:600]
        m = PROMULGATOR_CUT.search(text)
        return (text[:m.start()] if m else text[:250]).lower()

    @classmethod
    def classify_entity(cls, title: str, doc_type: str, preamble: str = "",
                        body: str = "") -> tuple[str, str]:
        """Who issued this act.

        The promulgation formula is authoritative and is tried first; the title
        is a fallback, because a title names the subject matter and only
        sometimes the issuer. Federal acts are last: `doc_type` alone cannot
        distinguish a federal ministerial decree from a regional one.
        """
        prom = cls.promulgator(preamble, body)
        for pattern, entity, level in ENTITY_PATTERNS:
            if re.search(pattern, prom):
                return entity, level

        t = (title or "").lower()
        for pattern, entity, level in ENTITY_PATTERNS + TITLE_ONLY_PATTERNS:
            if re.search(pattern, t):
                return entity, level

        if str(doc_type or "").strip().lower() in FEDERAL_FORMS:
            return "Federal", "federal"
        return "Unknown", "unknown"

    @staticmethod
    def classify_act_form(title: str, doc_type: str) -> str:
        t = (title or "").lower()
        if "collectieve arbeidsovereenkomst" in t or "convention collective" in t:
            return "cao"
        return str(doc_type or "").strip().lower().replace(" ", "_") or "unknown"

    # ---------------- driver -----------------------------------------------

    @staticmethod
    def load(source, text_col: str = "long_text") -> pd.DataFrame:
        """Read a corpus. Parquet is preferred and used automatically.

        Parquet keeps real dtypes (dates stay dates rather than becoming Excel
        serial numbers) and never truncates a cell at 32,767 characters, which
        an .xlsx round-trip silently does to long act bodies. If given an .xlsx
        path, we look for a .parquet sibling and use that instead.
        """
        if isinstance(source, pd.DataFrame):
            return source.copy()

        path = Path(source)
        if path.suffix.lower() in {".xlsx", ".xls"}:
            sibling = path.with_suffix(".parquet")
            if sibling.exists():
                print(f"  using {sibling.name} instead of {path.name} "
                      f"(parquet preserves dtypes and full-length text)")
                path = sibling
            else:
                warnings.warn(
                    f"Reading {path.name}: Excel truncates cells at "
                    f"{EXCEL_CELL_CHAR_LIMIT:,} characters and turns dates into "
                    f"serial numbers. Export a .parquet instead.",
                    stacklevel=2)

        if path.suffix.lower() == ".parquet":
            return pd.read_parquet(path)
        if path.suffix.lower() in {".csv", ".tsv"}:
            sep = "\t" if path.suffix.lower() == ".tsv" else ","
            return pd.read_csv(path, sep=sep)
        return pd.read_excel(path)

    @staticmethod
    def reassemble_chunks(df: pd.DataFrame, text_col: str = "long_text",
                          join: str = "") -> pd.DataFrame:
        """Collapse a chunked table into one row per act.

        `law_chunks` stores fragments, and a fragment is unparseable: article
        numbering restarts, the zone splitter finds no enacting formula, and a
        document can end mid-preamble with every operative provision in a
        sibling row. Chunks are joined in `id` order.

        The default join is "" (no separator) because chunk boundaries commonly
        fall mid-sentence; a newline there would create a false line break that
        the article rule then reads as a provision boundary.
        """
        if "numac" not in df.columns:
            return df
        per_doc = df.groupby("numac").size()
        if (per_doc <= 1).all():
            return df

        n_multi = int((per_doc > 1).sum())
        print(f"  table is chunked: {n_multi:,} acts span multiple rows "
              f"(max {per_doc.max()}); reassembling by numac")

        order = ["numac", "id"] if "id" in df.columns else ["numac"]
        df = df.sort_values(order)

        agg = {text_col: (text_col, lambda s: join.join(s.astype(str)))}
        for col in df.columns:
            if col not in {text_col, "numac"}:
                agg[col] = (col, "first")
        return df.groupby("numac", as_index=False).agg(**agg)

    def process(self, source, text_col: str = "long_text",
                reassemble: bool = True) -> pd.DataFrame:
        df = self.load(source, text_col=text_col)
        df = df.loc[:, ~df.columns.str.startswith("Unnamed")]
        if reassemble:
            df = self.reassemble_chunks(df, text_col=text_col)

        rows = []
        for _, r in df.iterrows():
            raw = str(r.get(text_col, "") or "")
            text = self.normalise(raw)

            lang, _conf = self.detect_lang(text)
            profile = LANG_PROFILES.get(lang, NL)

            text = self.repair_glue(text, profile)
            text = self._apply_outside_quotes(
                text,
                lambda s: self.split_headed_articles(
                    self.inject_structure(s, profile), profile))

            zones = self.split_zones(text, profile)
            body = (zones["enacting"] + "\n\n" + zones["annex"]).strip()

            n_articles = len(re.findall(
                rf"(?m)^(?:{profile.marker_alt})\s*\d", body))
            # triage and the gate flags no longer ship as columns, but they
            # still decide `disposition`, which is the column that matters.
            code, _note = self.triage(r.get("title", ""))
            entity, level = self.classify_entity(
                r.get("title", ""), r.get("doc_type", ""),
                preamble=zones.get("preamble", ""),
                body=zones.get("enacting", ""))

            flags = []
            if text.count('"') % 2:
                flags.append("unbalanced_quotes")
            if n_articles == 0:
                flags.append("no_articles")
            if not zones["zone_ok"]:
                flags.append("zone_split_failed")
            if len(body) < self.min_body_chars:
                flags.append("too_short")

            if code in TRIAGE_REJECT:
                disposition = "triaged_no_ab"
            elif flags:
                disposition = "gated_unknown"
            else:
                disposition = "to_llm"

            out = dict(
                # numac is an identifier, not a quantity. Leading zeros are
                # meaningful and Excel renders an int as 2,024,206,098, so it
                # stays a string end to end.
                numac=self.as_id(r.get("numac")),
                act_date=self.parse_title_date(r.get("title")),
                pub_date_iso=self.parse_pub_date(r.get("pub_date_iso")),
                url=r.get("url"),
                title=r.get("title"),
                doc_type=r.get("doc_type"),
                lang=lang,
                entity=entity,
                level=level,
                act_form=self.classify_act_form(r.get("title", ""),
                                                r.get("doc_type", "")),
                n_articles=n_articles,
                zone_rule=zones["zone_rule"],
                disposition=disposition,
                preamble=zones.get("preamble", ""),
                enacting=zones.get("enacting", ""),
                annex=zones.get("annex", ""),
                raw_text=raw,
            )
            out["llm_text"] = self.build_llm_text(out, zones, text)
            for c in self.keep_cols:
                if c in df.columns:
                    out[c] = r.get(c)
            rows.append(out)

        cols = self.OUTPUT_COLS + [c for c in self.keep_cols if c in df.columns]
        out = pd.DataFrame(rows)[cols]
        out["numac"] = out["numac"].astype("string")
        for c in ("act_date", "pub_date_iso"):
            out[c] = pd.to_datetime(out[c], errors="coerce")
        return out


def write_excel(df: pd.DataFrame, path) -> None:
    """Convenience copy of the cleaned frame. Parquet stays the source of truth.

    Two things have to be forced or Excel silently corrupts them:

    `datetime_format` — without it the previous export wrote every act_date as
    1970-01-01 00:00:25.569, the Unix epoch plus 25569 milliseconds. 25569 is
    the number of days between the Excel epoch (1899-12-30) and the Unix epoch,
    so the writer had emitted the epoch *offset constant* in place of each
    date and then read it back on the wrong time unit. The dates in the parquet
    were correct throughout; only the spreadsheet was wrong.

    Cell truncation — Excel caps a cell at 32,767 characters and drops the rest
    without warning. `llm_text` and `raw_text` routinely exceed that, so the
    truncation is reported here rather than discovered downstream.
    """
    export = df.copy()

    # Test by exclusion, not by naming the string dtypes: pandas spells them
    # 'object', 'string' and 'str' depending on version and backend, and a
    # check that misses one lets openpyxl do the truncating instead.
    for col in export.columns:
        s = export[col]
        if (pd.api.types.is_numeric_dtype(s)
                or pd.api.types.is_datetime64_any_dtype(s)
                or pd.api.types.is_bool_dtype(s)):
            continue
        as_text = s.astype(str)
        too_long = as_text.str.len() > EXCEL_CELL_CHAR_LIMIT
        if too_long.any():
            print(f"  WARNING: {int(too_long.sum())} cells in '{col}' "
                  f"truncated for Excel (parquet keeps the full text)")
            export[col] = as_text.where(~too_long,
                                        as_text.str[:EXCEL_CELL_CHAR_LIMIT])

    date_cols = [i for i, c in enumerate(export.columns, start=1)
                 if pd.api.types.is_datetime64_any_dtype(export[c])]

    with pd.ExcelWriter(path, engine="openpyxl",
                        datetime_format="YYYY-MM-DD",
                        date_format="YYYY-MM-DD") as writer:
        export.to_excel(writer, sheet_name="cleaned", index=False)

        # ExcelWriter's datetime_format is not always honoured, and the default
        # carries a 00:00:00 tail on dates that have no time component. Stamp
        # the format on the cells directly.
        ws = writer.sheets["cleaned"]
        for idx in date_cols:
            for row in ws.iter_rows(min_col=idx, max_col=idx, min_row=2):
                for cell in row:
                    cell.number_format = "YYYY-MM-DD"


if __name__ == "__main__":
    import sys

    def find_root(start: Path, marker: str = "data") -> Path:
        """Walk up until a directory containing `marker/` is found.

        Counting parents by hand breaks every time the module moves. This
        anchors on the project layout instead.
        """
        for parent in [start, *start.parents]:
            if (parent / marker).is_dir():
                return parent
        return start

    ROOT = find_root(Path(__file__).resolve().parent)
    DEFAULT_IN = ROOT / "data" / "law_chunks_temporal.parquet"
    in_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_IN

    if not in_path.exists():
        # The export script may have written only the .xlsx.
        alt = in_path.with_suffix(".xlsx")
        if alt.exists():
            print(f"{in_path.name} not found; falling back to {alt.name}")
            in_path = alt
        else:
            raise SystemExit(
                f"No corpus found at {in_path} (or .xlsx). "
                f"Run the export script first, or pass a path as an argument.")

    cleaner = StaatsbladCleaner(
        keep_cols=["Classification Status", "SCM Burden Verdict"])
    out = cleaner.process(in_path)

    out_path = in_path.with_name(f"cleaned_{in_path.stem}.parquet")
    out.to_parquet(out_path, index=False)
    print(f"\nwrote {out_path}")

    write_excel(out, out_path.with_suffix(".xlsx"))
    print(f"wrote {out_path.with_suffix('.xlsx')}")

    print(f"\n{len(out)} documents\n")
    print(out["disposition"].value_counts().to_string())
    print()
    print(out["lang"].value_counts().to_string())

    missing_date = int(out["act_date"].isna().sum())
    missing_pub = int(out["pub_date_iso"].isna().sum())
    missing_url = int(out["url"].isna().sum())
    print(f"\nact_date missing: {missing_date}/{len(out)}   "
          f"pub_date_iso missing: {missing_pub}/{len(out)}   "
          f"url missing: {missing_url}/{len(out)}")

    # act_date precedes publication. A negative lag means one of the two dates
    # is wrong, so it is surfaced here rather than left for the analysis.
    lag = (out["pub_date_iso"] - out["act_date"]).dt.days.dropna()
    if len(lag):
        print(f"signature-to-publication lag (days): median {lag.median():.0f}, "
              f"min {lag.min():.0f}, max {lag.max():.0f}")
        if (lag < 0).any():
            print(f"  WARNING: {int((lag < 0).sum())} acts publish BEFORE their "
                  f"title date — check those rows")
    if missing_date:
        print("  titles with no leading date:")
        for t in out.loc[out["act_date"].isna(), "title"].head(10):
            print(f"    {str(t)[:120]}")

    print()
    print(out[["numac", "act_date", "pub_date_iso", "lang", "entity",
               "n_articles", "zone_rule", "disposition"]]
          .head(40).to_string(index=False))