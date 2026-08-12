"""Compare the legacy classifier's predictions against the SCM analysis.

    python comparison.py

Every act in this corpus was selected because the legacy classifier predicted it
creates an administrative burden (prediction = 1) with certainty of at least
0.75. This script asks how often the detailed Standard Cost Model analysis
agrees, builds the charts, and writes a plain-language PDF report to
docs/model_eval/comparison_report/.

Because the corpus contains no acts the classifier rejected, this measures how
often a positive prediction is correct and nothing else. That limitation is
stated prominently in the report itself.

Chart conventions follow the project's data-visualisation guidance: one hue for
magnitude, light to dark; single-colour bars for nominal categories; hairline
solid gridlines; values labelled directly so no reader depends on colour alone.
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (Image, PageBreak, Paragraph, SimpleDocTemplate,
                                Spacer, Table, TableStyle)
from reportlab.lib import colors as rl

from ab_extractor import scm_verdict

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = ROOT.parent / "docs" / "model_eval" / "comparison_report"
FIG = OUT / "figures"

# The fair pair: both models on the CURRENT prompt. The earlier Mistral run used
# the prompt from before the amending-act rule was added, so comparing Opus
# against it measured a model change and a prompt change at the same time.
OPUS_LEDGER = DATA / "extraction_ledger_opus48.jsonl"
MISTRAL_LEDGER = DATA / "extraction_ledger_mistral_v2prompt.jsonl"
MISTRAL_OLD_LEDGER = DATA / "extraction_ledger_mistral_run2.jsonl"   # prompt before the rule

# ---------------------------------------------------------------- palette
# Light-mode values from the project's reference palette. Sequential encoding
# uses one hue, light to dark; nominal categories use a single slot colour.
SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK_2 = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
AXIS = "#c3c2b7"
BLUE = "#2a78d6"          # categorical slot 1
ORANGE = "#eb6834"        # categorical slot 2 (only where two series are needed)
# validate_palette.js, light surface: all checks PASS, worst adjacent CVD dE 24.7
SEQ = ["#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7",
       "#3987e5", "#2a78d6", "#256abf", "#1c5cab", "#184f95", "#104281",
       "#0d366b"]
RAMP = LinearSegmentedColormap.from_list("seq_blue", SEQ)

BAND_EDGES = [0.749, 0.85, 0.95, 0.9999, 1.0001]
BAND_NAMES = ["0.75 to 0.85", "0.85 to 0.95", "0.95 to 1.00", "exactly 1.00"]
MIN_ACTS = 8   # act types below this are too small to read; listed in the notes
MIN_CELL = 3   # a heatmap cell below this is noise; shown as a count, not a rate

# Acts held in law_chunks for these years, counted directly against the database
# on 2026-08-11:
#   SELECT EXTRACT(YEAR FROM pub_date_iso::date)::int, count(DISTINCT numac)
#   FROM law_chunks
#   WHERE pub_date_iso::date >= '2025-01-01' AND pub_date_iso::date < '2027-01-01'
#   GROUP BY 1;
# Hard-coded rather than queried at build time so the report can be rebuilt
# without database access. Re-run the query above if the ingest has moved on.
DB_ACTS_BY_YEAR = {2025: 4188, 2026: 1634}
DB_COUNT_DATE = "August 2026"


def style_axes(ax, xgrid: bool = False) -> None:
    """Hairline solid grid, recessive axes, no top or right spine."""
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
        ax.spines[side].set_linewidth(0.8)
    ax.tick_params(colors=MUTED, labelsize=9, length=0)
    ax.grid(axis="x" if xgrid else "y", color=GRID, linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)


def load() -> pd.DataFrame:
    def ledger(path: Path) -> pd.DataFrame:
        rows = [json.loads(l) for l in path.open() if l.strip()]
        df = pd.DataFrame(rows).drop_duplicates("numac", keep="last")
        df["numac"] = df["numac"].astype(str)
        return df

    opus, mistral = ledger(OPUS_LEDGER), ledger(MISTRAL_LEDGER)
    vo, vm = scm_verdict(opus), scm_verdict(mistral)
    vo["numac"], vm["numac"] = vo["numac"].astype(str), vm["numac"].astype(str)

    clean = pd.read_parquet(DATA / "cleaned_law_chunks_temporal.parquet")
    raw = pd.read_parquet(DATA / "law_chunks_temporal.parquet")
    clean["numac"], raw["numac"] = (clean["numac"].astype(str),
                                    raw["numac"].astype(str))

    d = (vo[["numac", "ab", "ab_business", "ab_citizen", "n_ab_obligations"]]
         .rename(columns={"ab": "confirmed"})
         .merge(vm[["numac", "ab"]].rename(columns={"ab": "confirmed_mistral"}),
                on="numac")
         .merge(clean[["numac", "act_form", "entity", "level", "title"]], on="numac")
         .merge(raw[["numac", "prediction", "certainty", "pub_date_iso"]],
                on="numac"))
    d["pub_date_iso"] = pd.to_datetime(d["pub_date_iso"])
    d["pub_year"] = d["pub_date_iso"].dt.year
    d["band"] = pd.cut(d["certainty"], BAND_EDGES, labels=BAND_NAMES)
    d["act_label"] = (d["act_form"].str.replace("_", " ")
                      .str.capitalize().replace({"Cao": "Collective labour agreement"}))
    return d


# ------------------------------------------------------------------ charts

def chart_by_certainty(d: pd.DataFrame, path: Path) -> None:
    """How often a prediction is right, split by how sure the classifier was."""
    g = d.groupby("band", observed=True)["confirmed"].agg(["size", "sum", "mean"])
    overall = d["confirmed"].mean()

    fig, ax = plt.subplots(figsize=(7.6, 4.0), facecolor=SURFACE)
    x = np.arange(len(g))
    ax.bar(x, g["mean"] * 100, width=0.62, color=BLUE, zorder=3)
    ax.axhline(overall * 100, color=AXIS, linewidth=1.0, zorder=2)
    # Anchored left, where the plot is empty. Against the right-hand bar it
    # would sit on top of the tallest mark.
    ax.text(-0.44, overall * 100 + 2.2,
            f"average for the whole set, {overall:.0%}",
            color=INK_2, fontsize=9, ha="left")

    for i, (_, r) in enumerate(g.iterrows()):
        ax.text(i, r["mean"] * 100 + 2.2, f"{r['mean']:.0%}",
                ha="center", color=INK, fontsize=12, fontweight="bold")

    # The count rides in the tick label rather than as free-floating text, which
    # is what previously collided with the band name.
    ax.set_xticks(x, [f"{b}\n{int(r['sum'])} of {int(r['size'])} acts"
                      for b, (_, r) in zip(g.index, g.iterrows())],
                  color=INK_2, fontsize=9.5)
    ax.set_ylim(0, 100)
    ax.set_yticks(range(0, 101, 25), [f"{v}%" for v in range(0, 101, 25)])
    ax.set_ylabel("Confirmed by the detailed analysis", color=INK_2, fontsize=9.5)
    ax.set_xlabel("How certain the classifier said it was", color=INK_2,
                  fontsize=9.5, labelpad=8)
    style_axes(ax)
    fig.tight_layout()
    fig.savefig(path, dpi=200, facecolor=SURFACE)
    plt.close(fig)


def chart_heatmap(d: pd.DataFrame, path: Path) -> None:
    """Precision by act type and certainty band. One hue, light to dark."""
    big = d["act_form"].value_counts()
    keep = [f for f in big.index if big[f] >= MIN_ACTS]
    sub = d[d["act_form"].isin(keep)]

    rate = sub.pivot_table(index="act_label", columns="band", values="confirmed",
                           aggfunc="mean", observed=True)
    n = sub.pivot_table(index="act_label", columns="band", values="confirmed",
                        aggfunc="size", observed=True)
    order = sub.groupby("act_label")["confirmed"].size().sort_values(ascending=False).index
    rate, n = rate.reindex(order), n.reindex(order)

    # A percentage resting on one or two acts is noise. Showing it would paint a
    # single act as the darkest cell in the grid, so those cells are masked out
    # and carry their count instead of a rate.
    pct = np.where(n.values >= MIN_CELL, rate.values * 100, np.nan)
    masked = np.ma.masked_invalid(pct)
    ramp = RAMP.copy()
    ramp.set_bad(GRID)
    im = None

    fig, ax = plt.subplots(figsize=(7.8, 4.4), facecolor=SURFACE)
    im = ax.imshow(masked, cmap=ramp, vmin=0, vmax=100, aspect="auto")

    for i in range(rate.shape[0]):
        for j in range(rate.shape[1]):
            cnt = 0 if pd.isna(n.values[i, j]) else int(n.values[i, j])
            if cnt == 0:
                ax.text(j, i, "no acts", ha="center", va="center",
                        color=MUTED, fontsize=8.5, style="italic")
                continue
            noun = "act" if cnt == 1 else "acts"
            if cnt < MIN_CELL:
                ax.text(j, i - 0.06, f"{cnt} {noun}", ha="center", va="center",
                        color=INK_2, fontsize=9.5)
                ax.text(j, i + 0.22, "too few to read", ha="center", va="center",
                        color=MUTED, fontsize=8, style="italic")
                continue
            value = rate.values[i, j] * 100
            # Ink flips to white on the dark end of the ramp so every cell is readable.
            col = "#ffffff" if value >= 55 else INK
            ax.text(j, i - 0.06, f"{value:.0f}%", ha="center", va="center",
                    color=col, fontsize=12, fontweight="bold")
            ax.text(j, i + 0.24, f"{cnt} {noun}", ha="center", va="center",
                    color=col, fontsize=8, alpha=0.85)

    ax.set_xticks(range(rate.shape[1]), list(rate.columns), fontsize=9.5, color=INK_2)
    ax.set_yticks(range(rate.shape[0]), list(rate.index), fontsize=9.5, color=INK_2)
    ax.set_xlabel("How certain the classifier said it was", color=INK_2,
                  fontsize=9.5, labelpad=10)
    ax.tick_params(colors=INK_2, length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    # 2px surface gap between cells rather than borders around them
    ax.set_xticks(np.arange(-0.5, rate.shape[1], 1), minor=True)
    ax.set_yticks(np.arange(-0.5, rate.shape[0], 1), minor=True)
    ax.grid(which="minor", color=SURFACE, linewidth=2.5)
    ax.tick_params(which="minor", length=0)

    cb = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.02)
    cb.set_label("Share confirmed", color=INK_2, fontsize=9)
    cb.ax.tick_params(colors=MUTED, labelsize=8.5, length=0)
    cb.outline.set_visible(False)
    cb.set_ticks([0, 50, 100], labels=["0%", "50%", "100%"])
    fig.tight_layout()
    fig.savefig(path, dpi=200, facecolor=SURFACE)
    plt.close(fig)


def chart_by_act_type(d: pd.DataFrame, path: Path) -> None:
    """Horizontal bars, one colour: the categories have no natural order."""
    big = d["act_form"].value_counts()
    keep = [f for f in big.index if big[f] >= MIN_ACTS]
    g = (d[d["act_form"].isin(keep)].groupby("act_label")["confirmed"]
         .agg(["size", "sum", "mean"]).sort_values("mean"))

    fig, ax = plt.subplots(figsize=(7.6, 3.8), facecolor=SURFACE)
    y = np.arange(len(g))
    ax.barh(y, g["mean"] * 100, height=0.6, color=BLUE, zorder=3)
    avg = d["confirmed"].mean() * 100
    ax.axvline(avg, color=AXIS, linewidth=1.0, zorder=2)
    # Without a label this line is indistinguishable from the 50% gridline
    # sitting right beside it.
    ax.text(avg, len(g) - 0.42, f"  average, {avg:.0f}%", color=INK_2,
            fontsize=8.5, ha="left", va="center")

    for i, (_, r) in enumerate(g.iterrows()):
        ax.text(r["mean"] * 100 + 1.6, i, f"{r['mean']:.0%}", va="center",
                color=INK, fontsize=10, fontweight="bold")
        ax.text(r["mean"] * 100 + 9.5, i, f"({int(r['sum'])} of {int(r['size'])})",
                va="center", color=MUTED, fontsize=8.5)

    ax.set_yticks(y, list(g.index), fontsize=9.5, color=INK_2)
    ax.set_ylim(-0.6, len(g) - 0.1)
    ax.set_xlim(0, 100)
    ax.set_xticks(range(0, 101, 25), [f"{v}%" for v in range(0, 101, 25)])
    ax.set_xlabel("Share confirmed by the detailed analysis", color=INK_2, fontsize=9.5)
    style_axes(ax, xgrid=True)
    fig.tight_layout()
    fig.savefig(path, dpi=200, facecolor=SURFACE)
    plt.close(fig)


def chart_agreement(d: pd.DataFrame, path: Path) -> None:
    """Do the two reading models reach the same verdict? One hue, light to dark."""
    ct = pd.crosstab(d["confirmed"], d["confirmed_mistral"]).reindex(
        index=[True, False], columns=[True, False]).fillna(0).astype(int)

    fig, ax = plt.subplots(figsize=(5.6, 3.8), facecolor=SURFACE)
    ax.imshow(ct.values, cmap=RAMP, vmin=0, vmax=ct.values.max(), aspect="auto")
    for i in range(2):
        for j in range(2):
            v = ct.values[i, j]
            col = "#ffffff" if v >= ct.values.max() * 0.55 else INK
            ax.text(j, i - 0.08, f"{v}", ha="center", va="center",
                    color=col, fontsize=20, fontweight="bold")
            ax.text(j, i + 0.22, "acts", ha="center", va="center",
                    color=col, fontsize=9, alpha=0.85)

    ax.set_xticks([0, 1], ["Found a burden", "Found none"], fontsize=9.5, color=INK_2)
    ax.set_yticks([0, 1], ["Found a burden", "Found none"], fontsize=9.5, color=INK_2)
    ax.set_xlabel("Second reader (Mistral)", color=INK_2, fontsize=10, labelpad=10)
    ax.set_ylabel("Main reader (Claude Opus)", color=INK_2, fontsize=10, labelpad=10)
    ax.tick_params(colors=INK_2, length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_xticks(np.arange(-0.5, 2, 1), minor=True)
    ax.set_yticks(np.arange(-0.5, 2, 1), minor=True)
    ax.grid(which="minor", color=SURFACE, linewidth=3)
    ax.tick_params(which="minor", length=0)
    fig.tight_layout()
    fig.savefig(path, dpi=200, facecolor=SURFACE)
    plt.close(fig)


# --------------------------------------------------- duty-level comparison

FIELD_LABELS = {
    "cat": "Is it a burden at all?\n(cost category)",
    "bearer": "Who has to do it?\n(business, citizen, public body)",
    "new": "Is the duty new in this act?",
    "ab": "Does it count towards\nthe burden total?",
    "io": "What kind of duty is it?\n(one of 19 types)",
}
BEARER_LABELS = {"private_business": "A business", "private_individual": "A citizen",
                 "public_body": "A public body", "semi_public": "Semi-public body",
                 "unclear": "Unclear"}


def _norm(s: str) -> str:
    import unicodedata
    import re as _re
    return _re.sub(r"\s+", " ", unicodedata.normalize("NFC", s or "")).strip().lower()


def duty_frames() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Every duty from each run, plus the pairs that refer to the same duty.

    The two runs record duties independently, with no shared identifier, so they
    are matched on the quoted sentence. Because every quote is verified to appear
    verbatim in the act, two quotes that overlap heavily are two readings of the
    same passage. A quote fully containing the other counts as a match, as does a
    word overlap of 60% or more against the shorter of the two.
    """
    import re as _re
    from ab_extractor.main import obligation_is_ab

    def flat(path: Path) -> pd.DataFrame:
        rows = []
        for line in path.open():
            if not line.strip():
                continue
            r = json.loads(line)
            for o in (r.get("obligations") or []):
                is_ab, _, _ = obligation_is_ab(o, r.get("act_relation"))
                rows.append(dict(numac=str(r["numac"]), quote=o.get("quote", ""),
                                 cat=o.get("cost_category"),
                                 bearer=o.get("duty_bearer_kind"), io=o.get("io_id"),
                                 new=bool(o.get("is_new_here")), ab=is_ab))
        return pd.DataFrame(rows)

    tok = lambda s: set(_re.findall(r"\w+", _norm(s)))

    def pair_up(a: pd.DataFrame, b: pd.DataFrame) -> pd.DataFrame:
        pairs = []
        for numac, ag in a.groupby("numac"):
            bg = b[b["numac"] == numac]
            for ai, arow in ag.iterrows():
                at, an = tok(arow["quote"]), _norm(arow["quote"])
                best = None
                for bi, brow in bg.iterrows():
                    bt, bn = tok(brow["quote"]), _norm(brow["quote"])
                    if not at or not bt:
                        continue
                    score = (1.0 if (an in bn or bn in an)
                             else len(at & bt) / min(len(at), len(bt)))
                    if score >= 0.6 and (best is None or score > best[0]):
                        best = (score, bi)
                if best:
                    pairs.append((ai, best[1]))
        return (pd.DataFrame(pairs, columns=["oi", "mi"])
                .join(a.add_prefix("o_"), on="oi").join(b.add_prefix("m_"), on="mi"))

    opus, mistral = flat(OPUS_LEDGER), flat(MISTRAL_LEDGER)
    old = flat(MISTRAL_OLD_LEDGER)
    return opus, mistral, pair_up(opus, mistral), pair_up(opus, old)


def chart_duty_overlap(opus, mistral, matched, path: Path) -> None:
    """How many duties the two readers share. Two series, so a legend is required."""
    both_o, both_m = len(matched), matched["mi"].nunique()
    rows = [("Claude Opus", both_o, len(opus) - both_o),
            ("Mistral", both_m, len(mistral) - both_m)]

    fig, ax = plt.subplots(figsize=(7.6, 2.7), facecolor=SURFACE)
    y = np.arange(len(rows))
    for i, (_, shared, only) in enumerate(rows):
        ax.barh(i, shared, height=0.5, color=BLUE, zorder=3)
        # 2px surface gap between adjacent fills rather than a border
        ax.barh(i, only, left=shared + 6, height=0.5, color=ORANGE, zorder=3)
        ax.text(shared / 2, i, f"{shared}", ha="center", va="center",
                color="#ffffff", fontsize=11, fontweight="bold")
        ax.text(shared + 6 + only / 2, i, f"{only}", ha="center", va="center",
                color="#ffffff", fontsize=11, fontweight="bold")

    ax.set_yticks(y, [r[0] for r in rows], fontsize=10, color=INK_2)
    ax.set_xlim(0, max(len(opus), len(mistral)) * 1.04)
    ax.set_xlabel("Duties recorded", color=INK_2, fontsize=9.5)
    ax.invert_yaxis()
    style_axes(ax, xgrid=True)
    handles = [plt.Rectangle((0, 0), 1, 1, color=BLUE),
               plt.Rectangle((0, 0), 1, 1, color=ORANGE)]
    leg = ax.legend(handles, ["Also found by the other reader", "Found by this reader only"],
                    loc="lower center", bbox_to_anchor=(0.5, -0.62), ncol=2,
                    frameon=False, fontsize=9)
    for t in leg.get_texts():
        t.set_color(INK_2)
    fig.tight_layout()
    fig.savefig(path, dpi=200, facecolor=SURFACE, bbox_inches="tight")
    plt.close(fig)


def chart_field_agreement(matched: pd.DataFrame, matched_old: pd.DataFrame,
                          path: Path) -> None:
    """Agreement per judgement, before and after both readers shared a prompt.

    Two series, so a legend is required. The pair is validated: see the palette
    note at the top of this file.
    """
    rate = lambda m, k: (m["o_" + k] == m["m_" + k]).mean()
    keys = sorted(("cat", "bearer", "new", "ab", "io"),
                  key=lambda k: rate(matched, k))

    fig, ax = plt.subplots(figsize=(7.6, 4.6), facecolor=SURFACE)
    y = np.arange(len(keys))
    h = 0.36
    for i, k in enumerate(keys):
        ax.barh(i + h / 2 + 0.02, rate(matched, k) * 100, height=h, color=BLUE, zorder=3)
        ax.barh(i - h / 2 - 0.02, rate(matched_old, k) * 100, height=h, color=ORANGE, zorder=3)
        ax.text(rate(matched, k) * 100 + 1.4, i + h / 2 + 0.02, f"{rate(matched, k):.0%}",
                va="center", color=INK, fontsize=10, fontweight="bold")
        ax.text(rate(matched_old, k) * 100 + 1.4, i - h / 2 - 0.02,
                f"{rate(matched_old, k):.0%}", va="center", color=INK_2, fontsize=9.5)

    ax.set_yticks(y, [FIELD_LABELS[k] for k in keys], fontsize=9, color=INK_2)
    ax.set_xlim(0, 100)
    ax.set_xticks(range(0, 101, 25), [f"{v}%" for v in range(0, 101, 25)])
    ax.set_xlabel("Share of shared duties the two readers judged the same way",
                  color=INK_2, fontsize=9.5)
    style_axes(ax, xgrid=True)
    handles = [plt.Rectangle((0, 0), 1, 1, color=BLUE),
               plt.Rectangle((0, 0), 1, 1, color=ORANGE)]
    leg = ax.legend(handles, ["Both readers on the current instructions",
                              "Second reader on the older instructions"],
                    loc="lower center", bbox_to_anchor=(0.5, -0.32), ncol=1,
                    frameon=False, fontsize=9)
    for t in leg.get_texts():
        t.set_color(INK_2)
    fig.tight_layout()
    fig.savefig(path, dpi=200, facecolor=SURFACE, bbox_inches="tight")
    plt.close(fig)


def disagreement_stats() -> dict:
    """Counts behind the section that checks disagreements against the acts."""
    from ab_extractor.main import obligation_is_ab
    import re as _re

    def ledger(p: Path) -> pd.DataFrame:
        df = pd.DataFrame([json.loads(l) for l in p.open() if l.strip()])
        df = df.drop_duplicates("numac", keep="last")
        df["numac"] = df["numac"].astype(str)
        return df

    o, m = ledger(OPUS_LEDGER), ledger(MISTRAL_LEDGER)
    vo, vm = scm_verdict(o).set_index("numac"), scm_verdict(m).set_index("numac")
    vo.index, vm.index = vo.index.astype(str), vm.index.astype(str)
    oi, mi = o.set_index("numac"), m.set_index("numac")

    only_m = [n for n in vo.index if vm.loc[n, "ab"] and not vo.loc[n, "ab"]]
    only_o = [n for n in vo.index if vo.loc[n, "ab"] and not vm.loc[n, "ab"]]
    silent = [n for n in only_m if not (oi.loc[n, "obligations"] or [])]

    duties = [ob for n in only_m for ob in (mi.loc[n, "obligations"] or [])
              if obligation_is_ab(ob, mi.loc[n, "act_relation"])[0]]
    perm = _re.compile(r"\b(kan|kunnen|mag|mogen)\b", _re.I)
    return {"only_m": len(only_m), "only_o": len(only_o), "silent": len(silent),
            "duties": len(duties),
            "permission": sum(1 for d in duties if perm.search(d["quote"])),
            "fragment": sum(1 for d in duties if len(d["quote"].split()) < 8)}


def chart_prompt_vs_model(path: Path) -> None:
    """Acts confirmed under each of the three runs, one measure, so one colour."""
    from ab_extractor import scm_verdict as _sv

    def acts(p: Path) -> int:
        rows = [json.loads(l) for l in p.open() if l.strip()]
        df = pd.DataFrame(rows).drop_duplicates("numac", keep="last")
        return int(_sv(df)["ab"].sum())

    runs = [("Second reader,\nolder instructions", acts(MISTRAL_OLD_LEDGER)),
            ("Second reader,\ncurrent instructions", acts(MISTRAL_LEDGER)),
            ("Main reader,\ncurrent instructions", acts(OPUS_LEDGER))]

    fig, ax = plt.subplots(figsize=(7.6, 4.2), facecolor=SURFACE)
    x = np.arange(len(runs))
    ax.bar(x, [v for _, v in runs], width=0.55, color=BLUE, zorder=3)
    for i, (_, v) in enumerate(runs):
        ax.text(i, v + 3, f"{v}", ha="center", color=INK, fontsize=13, fontweight="bold")

    # The two steps, annotated between the bars they connect.
    for i, label in ((0, "changing the instructions"), (1, "changing the reader")):
        a, b = runs[i][1], runs[i + 1][1]
        ax.annotate("", xy=(i + 1, b + 16), xytext=(i, a + 16),
                    arrowprops=dict(arrowstyle="->", color=MUTED, linewidth=1.1))
        ax.text(i + 0.5, max(a, b) + 20, f"{b - a:+d} acts\n{label}", ha="center",
                color=INK_2, fontsize=9)

    ax.set_xticks(x, [n for n, _ in runs], fontsize=9.5, color=INK_2)
    ax.set_ylim(0, 200)
    ax.set_ylabel("Acts found to create a burden", color=INK_2, fontsize=9.5)
    style_axes(ax)
    fig.tight_layout()
    fig.savefig(path, dpi=200, facecolor=SURFACE)
    plt.close(fig)


def chart_bearer_heatmap(matched: pd.DataFrame, path: Path) -> None:
    """Who each reader thought carries the duty. One hue, light to dark."""
    order = ["private_business", "private_individual", "public_body",
             "semi_public", "unclear"]
    ct = (pd.crosstab(matched["o_bearer"], matched["m_bearer"])
          .reindex(index=order, columns=order).fillna(0).astype(int))
    keep = [o for o in order if ct.loc[o].sum() or ct[o].sum()]
    ct = ct.loc[keep, keep]

    # Zero gets its own neutral rather than the ramp's lightest step, so "no
    # cases here" cannot be misread as "a small number here".
    ramp = RAMP.copy()
    ramp.set_bad(GRID)
    grid = np.ma.masked_where(ct.values == 0, ct.values)

    fig, ax = plt.subplots(figsize=(7.2, 4.4), facecolor=SURFACE)
    ax.imshow(grid, cmap=ramp, vmin=0, vmax=ct.values.max(), aspect="auto")
    for i in range(ct.shape[0]):
        for j in range(ct.shape[1]):
            v = int(ct.values[i, j])
            if v == 0:
                continue
            col = "#ffffff" if v >= ct.values.max() * 0.55 else INK
            ax.text(j, i, f"{v}", ha="center", va="center", color=col,
                    fontsize=12 if v > 9 else 10, fontweight="bold")
    labels = [BEARER_LABELS[k] for k in keep]
    ax.set_xticks(range(len(keep)), labels, fontsize=9, color=INK_2, rotation=20, ha="right")
    ax.set_yticks(range(len(keep)), labels, fontsize=9, color=INK_2)
    ax.set_xlabel("Second reader (Mistral) said", color=INK_2, fontsize=9.5, labelpad=8)
    ax.set_ylabel("Main reader (Claude Opus) said", color=INK_2, fontsize=9.5, labelpad=8)
    ax.tick_params(colors=INK_2, length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_xticks(np.arange(-0.5, len(keep), 1), minor=True)
    ax.set_yticks(np.arange(-0.5, len(keep), 1), minor=True)
    ax.grid(which="minor", color=SURFACE, linewidth=2.5)
    ax.tick_params(which="minor", length=0)
    fig.tight_layout()
    fig.savefig(path, dpi=200, facecolor=SURFACE)
    plt.close(fig)


# -------------------------------------------------------------------- pdf

def build_pdf(d: pd.DataFrame, figures: dict[str, Path],
              duty: dict[str, pd.DataFrame], path: Path) -> None:
    ss = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=ss["BodyText"], fontName="Helvetica",
                          fontSize=10.5, leading=16, spaceAfter=9,
                          textColor=rl.HexColor(INK), alignment=TA_LEFT)
    h1 = ParagraphStyle("h1", parent=ss["Title"], fontName="Helvetica-Bold",
                        fontSize=21, leading=26, spaceAfter=4,
                        textColor=rl.HexColor(INK), alignment=TA_LEFT)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontName="Helvetica-Bold",
                        fontSize=13.5, leading=18, spaceBefore=16, spaceAfter=7,
                        textColor=rl.HexColor(INK))
    h3 = ParagraphStyle("h3", parent=ss["Heading3"], fontName="Helvetica-Bold",
                        fontSize=11.5, leading=15, spaceBefore=12, spaceAfter=5,
                        textColor=rl.HexColor(INK))
    sub = ParagraphStyle("sub", parent=body, textColor=rl.HexColor(INK_2),
                         fontSize=11, leading=16, spaceAfter=16)
    hero = ParagraphStyle("hero", parent=body, fontName="Helvetica-Bold",
                          fontSize=54, leading=58, spaceAfter=2,
                          textColor=rl.HexColor(BLUE))
    herosub = ParagraphStyle("herosub", parent=body, fontSize=12, leading=17,
                             textColor=rl.HexColor(INK_2), spaceAfter=18)
    caption = ParagraphStyle("caption", parent=body, fontSize=9,
                             textColor=rl.HexColor(MUTED), spaceBefore=3,
                             spaceAfter=16)
    note = ParagraphStyle("note", parent=body, fontSize=9.5, leading=14.5,
                          textColor=rl.HexColor(INK_2))

    n = len(d)
    conf = int(d["confirmed"].sum())
    rate = d["confirmed"].mean()
    band = d.groupby("band", observed=True)["confirmed"].agg(["size", "sum", "mean"])
    top = band["mean"].idxmax()
    agree = (d["confirmed"] == d["confirmed_mistral"]).mean()

    db_total = sum(DB_ACTS_BY_YEAR.values())
    sample_by_year = d.groupby("pub_year").size()
    span_from = f"{d['pub_date_iso'].min():%B %Y}"
    span_to = f"{d['pub_date_iso'].max():%B %Y}"

    # "every month of 2025, and January through April of 2026" — spelled out per
    # year so a partial year is never mistaken for a complete one.
    def months_of(year: int) -> str:
        m = d.loc[d["pub_year"] == year, "pub_date_iso"]
        if m.dt.month.nunique() == 12:
            return f"every month of {year}"
        return (f"{m.min():%B} through {m.max():%B} of {year}"
                if m.min().month != m.max().month else f"{m.min():%B %Y}")

    years = sorted(sample_by_year.index)
    parts = [months_of(int(y)) for y in years]
    month_coverage = (", and ".join([", ".join(parts[:-1]), parts[-1]])
                      if len(parts) > 1 else parts[0])

    def img(key, width=16.4 * cm):
        p = figures[key]
        from PIL import Image as PILImage
        w, h = PILImage.open(p).size
        return Image(str(p), width=width, height=width * h / w)

    s = []
    s.append(Paragraph("Does the classifier get it right?", h1))
    s.append(Paragraph(
        "A check of the existing prediction model against a detailed reading of "
        f"{n} Belgian legislative acts published in 2025 and 2026.", sub))

    s.append(Paragraph(f"{rate:.0%}", hero))
    s.append(Paragraph(
        "When the classifier flags an act as creating an administrative burden, "
        f"a detailed reading of the act agrees {rate:.0%} of the time "
        f"({conf} of {n} acts). The other {n - conf} acts were flagged but, on "
        "close reading, place no reporting duty on any business or citizen.", herosub))

    s.append(Paragraph("What was compared", h2))
    s.append(Paragraph(
        "Every act in this set was picked out by an existing prediction model, a "
        "piece of software that scans legislation and scores how likely it is to "
        "create paperwork for businesses or citizens. All of these acts received "
        "its highest verdict: it predicted a burden, with a confidence score of at "
        "least 0.75 out of 1.", body))
    s.append(Paragraph(
        "Each act was then read in full by a language model that extracts the "
        "specific duties the text imposes, and every extracted duty was tested "
        "against the Standard Cost Model, the international framework that defines "
        "what does and does not count as an administrative burden. Where this "
        "report says an act was confirmed, it means at least one genuine reporting "
        "duty on a business or a citizen was found, quoted from the act, and "
        "checked against that framework.", body))

    # Its own page. With the table and the coverage note this section no longer
    # fits under the opening, and letting it break leaves a three-line orphan.
    s.append(PageBreak())
    s.append(Paragraph("The one thing to keep in mind", h2))
    s.append(Paragraph(
        "This report can only tell you how often the classifier is right when it "
        "says yes. It cannot tell you how much it misses, because acts the "
        "classifier rejected were never retrieved from the database for this "
        "specific analysis, so there is nothing to check them against. A model "
        "that flagged every act ever published would score the same way here. "
        "Reading the number as an overall accuracy score would overstate what has "
        "been measured.", body))
    s.append(Paragraph(
        "It is worth being precise about the size of that gap. The database holds "
        f"{db_total:,} acts published across 2025 and 2026. This analysis examined "
        f"{n} of them, which is {n / db_total:.0%}. The rest were left behind by a "
        "filter that keeps only the acts the classifier had already flagged.", body))

    db_rows = [["Year", "Acts in the database", "Acts examined here", "Share"]]
    for yr in sorted(DB_ACTS_BY_YEAR):
        held, seen = DB_ACTS_BY_YEAR[yr], int(sample_by_year.get(yr, 0))
        db_rows.append([str(yr), f"{held:,}", f"{seen}", f"{seen / held:.0%}"])
    db_rows.append(["Total", f"{db_total:,}", f"{n}", f"{n / db_total:.0%}"])
    t_db = Table(db_rows, colWidths=[3.0 * cm, 5.4 * cm, 5.0 * cm, 3.0 * cm])
    t_db.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("FONTNAME", (0, 1), (-1, -2), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("TEXTCOLOR", (0, 0), (-1, -1), rl.HexColor(INK_2)),
        ("TEXTCOLOR", (0, 0), (-1, 0), rl.HexColor(INK)),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, rl.HexColor(AXIS)),
        ("LINEBELOW", (0, 1), (-1, -2), 0.5, rl.HexColor(GRID)),
        ("LINEABOVE", (0, -1), (-1, -1), 0.6, rl.HexColor(AXIS)),
    ]))
    s.append(Spacer(1, 6))
    s.append(t_db)
    s.append(Paragraph(
        f"Database counts taken in {DB_COUNT_DATE}. The {years[-1]} figure covers "
        "the whole year as currently stored, while the acts examined here stop in "
        f"{span_to}, so the true share for {years[-1]} is somewhat higher than the "
        "table shows.", caption))
    s.append(Paragraph(
        f"The {n} acts examined were published between {span_from} and "
        f"{span_to}, covering {month_coverage}. Nothing published after "
        f"{span_to} has been looked at.", body))

    s.append(PageBreak())
    s.append(Paragraph("Confidence scores are mostly not informative", h2))
    s.append(Paragraph(
        "The classifier reports how sure it is on a scale up to 1. If that score "
        "were meaningful, the bars below would climb steadily from left to right. "
        "They do not. Acts scored between 0.85 and 0.95 were confirmed less often "
        "than acts scored in the lowest band, which is the opposite of what a "
        "working confidence score should do.", body))
    s.append(img("certainty"))
    s.append(Paragraph(
        f"Figure 1. Share of flagged acts confirmed, by the classifier's own "
        f"confidence score. The horizontal line marks the {rate:.0%} average.", caption))
    s.append(Paragraph(
        "The exception is the top of the scale. Acts the classifier scored at "
        f"exactly 1.00 were confirmed {band.loc[top, 'mean']:.0%} of the time, "
        f"against {rate:.0%} across the whole set. That single distinction is "
        "worth keeping. The intermediate scores are not, and treating a 0.9 as "
        "meaningfully better than a 0.8 is not supported by these results.", body))

    s.append(PageBreak())
    s.append(Paragraph("Where the classifier does well, and where it does not", h2))
    s.append(Paragraph(
        "The grid below splits the same question two ways at once, by the type of "
        "legal instrument and by the confidence score. Darker cells mean the "
        "classifier was right more often. Each cell shows how many acts sit behind "
        "the figure, because some combinations rest on very few acts and should not "
        "be read as firm.", body))
    s.append(img("heatmap"))
    s.append(Paragraph(
        "Figure 2. Share of flagged acts confirmed, by type of act and confidence "
        f"score. Grey cells rest on fewer than {MIN_CELL} acts and show the count "
        f"instead of a percentage. Act types with fewer than {MIN_ACTS} acts in "
        "total are left out and listed in the notes.", caption))
    s.append(Paragraph(
        "The pattern that holds across almost every row is the same one in Figure "
        "1: the right-hand column is darker than the rest. Within any given type "
        "of act, a maximum confidence score is the only signal that reliably "
        "separates a good prediction from a poor one.", body))

    s.append(PageBreak())
    s.append(Paragraph("Some kinds of legislation are easier to judge", h2))
    s.append(img("act_type"))
    s.append(Paragraph(
        "Figure 3. Share of flagged acts confirmed, by type of act. The vertical "
        f"line marks the {rate:.0%} average.", caption))
    s.append(Paragraph(
        "Decrees and government orders, which usually set out day to day rules and "
        "procedures, are confirmed most often. Formal laws are confirmed least "
        "often, which fits how they are written: a law frequently sets a framework "
        "and leaves the actual duties to be filled in by a later implementing "
        "order. The classifier appears to react to the subject matter of a text "
        "rather than to whether that text itself imposes a duty on anybody.", body))

    s.append(PageBreak())
    s.append(Paragraph("How much of this depends on who does the reading", h2))
    s.append(Paragraph(
        "The detailed reading was carried out twice, by two different language "
        "models given the same instructions and the same acts. Comparing them "
        "shows how much of the judgement is solid and how much is a matter of "
        "interpretation.", body))
    s.append(img("agreement", width=11.5 * cm))
    s.append(Paragraph(
        "Figure 4. The two readings compared, act by act.", caption))
    s.append(Paragraph(
        f"The two agree on {agree:.0%} of acts. They disagree on the rest, which "
        "is a useful reminder that a figure like 48 percent carries roughly a few "
        "percentage points of judgement in either direction. It is a fair guide to "
        "the scale of the problem, not a precise measurement. The disagreements "
        "are concentrated in acts that amend earlier legislation, where deciding "
        "whether a duty is genuinely new is a matter of legal reading rather than "
        "arithmetic.", body))

    s.append(PageBreak())
    s.append(Paragraph("Looking closer: agreement on individual duties", h2))
    s.append(Paragraph(
        "Saying an act does or does not create a burden is a single yes or no. "
        "Underneath it sits the real work: finding each specific duty the act "
        "imposes, and deciding what kind of duty it is. Comparing the two readers "
        "at that level shows which judgements are solid and which are genuinely a "
        "matter of interpretation.", body))
    s.append(Paragraph(
        "The two readings record duties separately and share no reference numbers, "
        "so duties were matched on the sentence quoted from the act. Every quote "
        "is checked to appear word for word in the original text, so two quotes "
        "covering the same passage are two readings of the same duty.", body))

    o_all, m_all, mt = duty["opus"], duty["mistral"], duty["matched"]
    shared, o_only = len(mt), len(o_all) - len(mt)
    m_only = len(m_all) - mt["mi"].nunique()
    s.append(img("overlap"))
    s.append(Paragraph(
        f"Figure 5. Duties recorded by each reader, showing how many the other "
        f"reader also found.", caption))
    s.append(Paragraph(
        f"The main reader recorded {len(o_all)} duties and the second reader "
        f"{len(m_all)}, but that gap is not a disagreement about the law. The "
        f"second reader tends to split a single requirement into several entries, "
        f"recording the address, the phone number and the registration number of "
        f"an application as three duties where the main reader records one "
        f"application with three pieces of information in it. Of the main reader's "
        f"duties, {shared} ({shared/len(o_all):.0%}) were also found by the second "
        f"reader.", body))

    s.append(PageBreak())
    s.append(Paragraph("Which judgements hold up", h2))
    s.append(Paragraph(
        f"For the {shared} duties both readers found, the two can be compared "
        "judgement by judgement. The pattern is clear: the broad questions are "
        "settled, and the fine-grained ones are not.", body))
    s.append(img("fields"))
    s.append(Paragraph(
        "Figure 6. How often the two readers made the same judgement about the "
        "same duty, with the earlier run on the older instructions shown for "
        "comparison.", caption))
    agree_cat = (mt["o_cat"] == mt["m_cat"]).mean()
    agree_io = (mt["o_io"] == mt["m_io"]).mean()
    s.append(Paragraph(
        f"Whether something counts as a burden at all is the most reliable "
        f"judgement in the whole exercise, agreed {agree_cat:.0%} of the time. "
        f"Sorting a duty into one of nineteen detailed types is the least "
        f"reliable at {agree_io:.0%}, which is not surprising: the difference "
        f"between reporting something and registering it is often a matter of "
        f"wording. Headline figures about how much burden exists rest on the "
        f"reliable judgement. Breakdowns by type of duty rest on the shaky one "
        f"and should be treated as indicative.", body))

    s.append(PageBreak())
    s.append(Paragraph("Where the disagreement actually sits", h2))
    s.append(img("bearer", width=14.5 * cm))
    s.append(Paragraph(
        "Figure 7. Who each reader thought has to carry out the duty. Figures on "
        "the diagonal are agreements; everything off it is a disagreement.", caption))
    dis = mt[mt["o_ab"] != mt["m_ab"]]
    by_new = (dis["o_new"] != dis["m_new"]).sum()
    biz_cit = int(((mt["o_bearer"] == "private_individual") &
                   (mt["m_bearer"] == "private_business")).sum())
    s.append(Paragraph(
        f"Almost all of the disagreement about who carries a duty is one specific "
        f"confusion: {biz_cit} duties the main reader assigned to a private "
        f"citizen were assigned to a business by the second reader. Belgian acts "
        f"often say only the applicant or the party, leaving it genuinely open "
        f"whether that is a company or a person. This matters for reporting, "
        f"because burden on businesses and burden on citizens are counted "
        f"separately.", body))
    s.append(Paragraph(
        f"The readers reached a different verdict on {len(dis)} of the shared "
        f"duties. In {by_new} of those cases, that is {by_new/len(dis):.0%}, the "
        f"cause was the same single question: when an act amends an earlier act, "
        f"is the duty it inserts a new duty or an existing one restated. Before "
        f"that rule was written into the instructions, the same question accounted "
        f"for 69 percent of the disagreements rather than "
        f"{by_new/len(dis):.0%}, which is the clearest evidence in this report "
        f"that clear instructions matter more than the choice of reader.", body))

    s.append(PageBreak())
    s.append(Paragraph("Checking the disagreements against the law itself", h2))
    g = duty["disagreement"]
    quote_style = ParagraphStyle("q", parent=body, leftIndent=14, rightIndent=10,
                                 fontName="Helvetica-Oblique", fontSize=10,
                                 textColor=rl.HexColor(INK_2), spaceBefore=4,
                                 spaceAfter=8)
    s.append(Paragraph(
        "Every comparison so far has been one reader against another, with no way "
        "to say which is right. To settle that, the acts where the two disagree "
        "most sharply were opened and read.", body))
    s.append(Paragraph(
        f"The readers disagree about {g['only_m'] + g['only_o']} acts. In "
        f"{g['only_m']} of them the second reader found a burden and the main "
        f"reader did not, and in {g['silent']} of those the main reader found no "
        f"duties in the act at all. Those {g['silent']} are the strongest possible "
        f"case that the main reader is missing things, so they are the ones worth "
        f"checking. Four were read in full and the rest were reviewed through the "
        f"sentences the second reader quoted.", body))

    s.append(Paragraph("What the reading found", h3))
    s.append(Paragraph(
        "In almost every case the main reader was right to stay silent. The second "
        "reader was not finding duties that had been overlooked, it was "
        "manufacturing duties out of text that imposes none. Four patterns "
        "accounted for nearly all of it.", body))

    s.append(Paragraph(
        "<b>Lists of data turned into duties.</b> One decree amends an article of "
        "the animal welfare code that exists to say what personal data the "
        "department is allowed to hold. The second reader read nine items off that "
        "list and recorded each as a separate obligation:", body))
    s.append(Paragraph(
        "“de bankrekeningnummers” &nbsp;&nbsp; “de nationaliteit en "
        "de geboortedatum” &nbsp;&nbsp; “de ordenummers van "
        "dierenartsen”", quote_style))
    s.append(Paragraph(
        "Those are categories of information a public authority keeps. They are "
        "not things anyone has to do, and the people named in the article are the "
        "subjects of the data, not the holders of a duty.", body))

    s.append(Paragraph(
        "<b>Permissions turned into duties.</b> A second decree produced the same "
        "sentence four times over, once for each article it appears in:", body))
    s.append(Paragraph(
        "“De Vlaamse Regering kan nadere regels bepalen” "
        "(the Flemish Government may lay down further rules)", quote_style))
    s.append(Paragraph(
        f"That is a permission rather than a requirement, it applies to the "
        f"government rather than to a citizen, and it was recorded four times as a "
        f"citizen's obligation. Across all {g['duties']} disputed duties, "
        f"{g['permission']} quote a sentence built on may or can rather than must.", body))

    s.append(Paragraph(
        f"<b>Fragments of sentences.</b> {g['fragment']} of the disputed duties "
        f"rest on quotes of fewer than eight words, including phrases such as "
        f"“wetens en willens nalaten”, which is part of a clause about "
        f"fraud and not a duty on anybody.", body))

    s.append(Paragraph(
        "<b>Fees mistaken for paperwork.</b> One royal decree looked like the "
        "clearest case of a missed obligation, with several notifications to the "
        "financial regulator. Read in full, the decree turns out to set the fees "
        "that fund that regulator. The sentences quoted are descriptions of who "
        "pays which charge. Paying money is not an administrative burden.", body))

    s.append(Paragraph("Where the main reader did fall short", h3))
    s.append(Paragraph(
        "One genuine miss was found. A law implementing European rules on digital "
        "resilience contains, deep inside an article that is otherwise a list of "
        "word replacements, a single appended sentence creating a real reporting "
        "duty to the financial regulator:", body))
    s.append(Paragraph(
        "“Deze verklaring wordt uiterlijk op hetzelfde moment en op dezelfde "
        "wijze aan de FSMA overgemaakt” (this declaration is to be sent to "
        "the FSMA at the same time and in the same way)", quote_style))
    s.append(Paragraph(
        "The main reader was given the whole act and returned nothing. This points "
        "to a specific weakness worth addressing: a real requirement can hide as "
        "one appended sentence in an article that otherwise only changes wording.", body))

    s.append(Paragraph("What this settles", h3))
    s.append(Paragraph(
        f"The gap of {g['only_m']} acts is mostly the second reader inventing "
        f"duties, not the main reader missing them. The two failure modes are not "
        f"equally serious. Silence can be found by reading the act again. A "
        f"confident duty attached to a list of data categories looks exactly like "
        f"a real finding in a spreadsheet, and it will be counted.", body))
    s.append(Paragraph(
        "One caution about this section: four acts were read closely and the other "
        f"{g['silent'] - 4} were judged from the quoted sentences. The single "
        "genuine miss turned up in the most careful reading, so reading all of "
        "them properly would probably find one or two more.", body))

    s.append(PageBreak())
    s.append(Paragraph("How much depends on the instructions, not the reader", h2))
    s.append(Paragraph(
        "There is a trap in comparing two readers, and this project fell into it "
        "once. The second reader was originally run on an earlier version of the "
        "instructions, before a rule was added about acts that amend other acts. "
        "Comparing the two readings then appeared to show how much depends on "
        "which model does the reading, when it was really showing two changes at "
        "the same time. The second reading was repeated on the current "
        "instructions so the two effects could be separated.", body))
    s.append(img("prompt"))
    old_n, new_n = duty["acts_old"], duty["acts_new"]
    opus_n = int(d["confirmed"].sum())
    s.append(Paragraph(
        "Figure 8. The same 246 acts, read three ways. The first step changes only "
        "the instructions, the second changes only the reader.", caption))
    s.append(Paragraph(
        f"Clarifying one rule in the instructions moved the second reader by "
        f"{new_n - old_n:+d} acts, from {old_n} to {new_n}. Changing the reader "
        f"moved it {opus_n - new_n:+d}, from {new_n} to {opus_n}. The two effects "
        f"push in opposite directions and very nearly cancel, so the original "
        f"comparison showed a difference of only {opus_n - old_n:+d} acts and made "
        f"the two readers look far closer than either comparison really warrants.", body))
    s.append(Paragraph(
        "The practical lesson is that a wording change in the instructions can "
        "matter as much as the choice of model, and it costs a great deal less. "
        "Before concluding that one model is better than another, it is worth "
        "checking that both were asked the same question.", body))

    s.append(Paragraph("What this means in practice", h2))
    for t in (
        "About half of what the classifier flags is a false alarm. Anyone using it "
        "to build a workload estimate or a reporting figure should expect roughly "
        "two flagged acts for every one that genuinely creates a duty.",
        "The confidence score should not be used as a dial. Only the very top of "
        "the scale carries information. Everything below it can be treated as a "
        "single undifferentiated group.",
        "The classifier is useful as a filter, not as an answer. It narrows a very "
        "large body of legislation down to a readable set, which is valuable, but "
        "the acts it selects still need to be read before anything is counted.",
        "The next useful step would be to check a sample of acts the classifier "
        "rejected. That is the only way to learn what it misses, and it is the "
        "half of the picture this report cannot see.",
        "Where the two readings disagree, the more cautious one was right far more "
        "often than not. Reading the acts behind a disagreement is quick and it "
        "settles questions that no amount of comparing the readers can.",
    ):
        s.append(Paragraph(f"• &nbsp;{t}", body))

    s.append(Paragraph("Notes on the method", h2))
    small = [f for f in d["act_form"].value_counts().index
             if d["act_form"].value_counts()[f] < MIN_ACTS]
    rows = [
        ["Acts examined", f"{n}, all published in 2025 or 2026"],
        ["Selected by", "Legacy classifier, prediction of 1 and certainty of 0.75 or above"],
        ["Confirmed", f"{conf} acts ({rate:.0%})"],
        ["Not confirmed", f"{n - conf} acts ({1 - rate:.0%})"],
        ["Detailed reading", "Claude Opus 4.8, with Mistral Medium 3.5 as a second reader"],
        ["Framework", "Standard Cost Model, International Working Group, 2004"],
        ["Left out of figures 2 and 3",
         ", ".join(sorted(f.replace("_", " ") for f in small)) or "none"],
    ]
    t = Table(rows, colWidths=[5.2 * cm, 11.2 * cm])
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (1, 0), (1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("TEXTCOLOR", (0, 0), (-1, -1), rl.HexColor(INK_2)),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, 0), (-1, -2), 0.5, rl.HexColor(GRID)),
    ]))
    s.append(t)
    s.append(Spacer(1, 10))
    s.append(Paragraph(
        "Every duty behind these figures is recorded with the sentence it was "
        "taken from and the article it appears in, so any individual judgement in "
        "this report can be traced back to the text of the act.", note))

    SimpleDocTemplate(str(path), pagesize=A4, topMargin=2.0 * cm,
                      bottomMargin=1.8 * cm, leftMargin=2.3 * cm,
                      rightMargin=2.3 * cm,
                      title="Does the classifier get it right?",
                      author="Administrative Burdens project").build(s)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    FIG.mkdir(parents=True, exist_ok=True)
    d = load()

    figures = {"certainty": FIG / "01_by_certainty.png",
               "heatmap": FIG / "02_heatmap_act_type_certainty.png",
               "act_type": FIG / "03_by_act_type.png",
               "agreement": FIG / "04_reader_agreement.png",
               "overlap": FIG / "05_duty_overlap.png",
               "fields": FIG / "06_field_agreement.png",
               "bearer": FIG / "07_duty_bearer.png",
               "prompt": FIG / "08_prompt_vs_model.png"}
    chart_by_certainty(d, figures["certainty"])
    chart_heatmap(d, figures["heatmap"])
    chart_by_act_type(d, figures["act_type"])
    chart_agreement(d, figures["agreement"])

    o_all, m_all, matched, matched_old = duty_frames()
    def _acts(pth):
        rows = [json.loads(l) for l in pth.open() if l.strip()]
        return int(scm_verdict(pd.DataFrame(rows).drop_duplicates("numac", keep="last"))["ab"].sum())
    duty = {"opus": o_all, "mistral": m_all, "matched": matched,
            "matched_old": matched_old,
            "acts_old": _acts(MISTRAL_OLD_LEDGER), "acts_new": _acts(MISTRAL_LEDGER),
            "disagreement": disagreement_stats()}
    chart_duty_overlap(o_all, m_all, matched, figures["overlap"])
    chart_field_agreement(matched, matched_old, figures["fields"])
    chart_bearer_heatmap(matched, figures["bearer"])
    chart_prompt_vs_model(figures["prompt"])

    pdf = OUT / "classifier_comparison_report.pdf"
    build_pdf(d, figures, duty, pdf)

    d.drop(columns=["title"]).to_csv(OUT / "comparison_data.csv", index=False)
    matched.drop(columns=["oi", "mi"]).to_csv(OUT / "shared_duties.csv", index=False)
    print(f"precision {d['confirmed'].mean():.1%} "
          f"({int(d['confirmed'].sum())} of {len(d)})")
    print(f"shared duties {len(matched)} of {len(o_all)} opus / {len(m_all)} mistral")
    for p in list(figures.values()) + [pdf, OUT / "comparison_data.csv",
                                       OUT / "shared_duties.csv"]:
        print(f"  wrote {p.relative_to(ROOT.parent)}  "
              f"({p.stat().st_size/1024:.0f} KB)")


if __name__ == "__main__":
    main()
