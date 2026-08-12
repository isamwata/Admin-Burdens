"""Six-document smoke test for Claude Opus 4.8, against a fresh ledger.

    python smoke_test_opus.py

Runs the extraction pipeline over six deliberately-chosen documents and prints a
side-by-side comparison with the Mistral baseline on the SAME six. Costs roughly
$0.70. The point is to answer three questions before committing ~$28 to a full
run:

  1. Does the account work at all, and does Opus accept our strict schema?
  2. Does max_tokens=32000 actually clear the obligation-dense documents that
     had no headroom at 8000?
  3. Is Opus's output good enough, and cheap enough, to be worth the switch?

WRITES TO A NEW LEDGER. It never touches extraction_ledger_mistral_run2.jsonl —
the extractor resumes from whatever ledger it is given, so pointing Opus at the
Mistral ledger would skip all 246 documents as already done AND destroy the
comparison by mixing two models in one file.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from ab_extractor import AccountError, ObligationExtractor, scm_verdict

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"

MODEL = "anthropic/claude-opus-4.8"
BASELINE_LEDGER = DATA / "extraction_ledger_mistral_run2.jsonl"
SMOKE_LEDGER = DATA / "smoke_opus48_6docs_ledger.jsonl"   # new file, never reused
CLEAN_CORPUS = DATA / "cleaned_law_chunks_temporal.parquet"


def pick_documents(baseline: pd.DataFrame) -> pd.DataFrame:
    """Six documents chosen to exercise the things most likely to break.

    Deterministic: the selection is derived from the baseline ledger, so the same
    ledger always yields the same six. Ties break on `numac` for stability.

    The old smoke test used six documents that all returned zero obligations. It
    proved the plumbing worked and nothing else — a model that silently returned
    an empty list for every input would have passed it. These six are picked so
    that a wrong answer is visible:

      2 densest      the documents that had no headroom at max_tokens=8000.
                     If the new ceiling is wrong, it fails here first.
      1 worst quotes the document Opus most has to work at to satisfy the
                     verbatim-quote rule.
      2 median       ordinary acts — the behaviour that generalises.
      1 empty        an act Mistral found no obligation in. Guards the opposite
                     failure from the rest: inventing duties that aren't there.
    """
    ok = baseline[baseline["error"].isna()].sort_values("numac")
    chosen: dict[str, str] = {}

    def take(rows: pd.DataFrame, why: str, n: int = 1) -> None:
        for numac in rows["numac"].astype(str):
            if len(chosen) >= 6 or numac in chosen:
                continue
            chosen[numac] = why
            n -= 1
            if n == 0:
                return

    take(ok.sort_values(["n_obligations_returned", "numac"], ascending=[False, True]),
         "densest — stresses max_tokens", n=2)
    take(ok[ok["n_quotes_rejected"] > 0]
         .sort_values(["quote_reject_rate", "numac"], ascending=[False, True]),
         "worst quote-rejection rate")
    median = ok["n_obligations_returned"].median()
    take(ok.assign(d=(ok["n_obligations_returned"] - median).abs())
           .sort_values(["d", "numac"]),
         "median density", n=2)
    take(ok[ok["n_obligations_returned"] == 0], "no obligations found")

    out = ok[ok["numac"].astype(str).isin(chosen)].copy()
    out["picked_because"] = out["numac"].astype(str).map(chosen)
    return out.sort_values("n_obligations_returned", ascending=False)


def main() -> None:
    if not BASELINE_LEDGER.exists():
        raise SystemExit(f"baseline ledger not found: {BASELINE_LEDGER}")

    baseline = pd.DataFrame(
        [json.loads(l) for l in BASELINE_LEDGER.open() if l.strip()]
    ).drop_duplicates("numac", keep="last")
    baseline["numac"] = baseline["numac"].astype(str)

    picks = pick_documents(baseline)
    clean = pd.read_parquet(CLEAN_CORPUS)
    clean["numac"] = clean["numac"].astype(str)
    work = clean[clean["numac"].isin(picks["numac"])]

    print(f"model  : {MODEL}")
    print(f"ledger : {SMOKE_LEDGER}"
          f"{'  (EXISTS — already-done documents will be skipped)' if SMOKE_LEDGER.exists() else '  (new)'}")
    print(f"\nselected {len(work)} of {len(baseline)} documents:\n")
    print(f"  {'numac':<12} {'Mistral obl':>11} {'chars':>7}  why")
    for _, r in picks.iterrows():
        print(f"  {r['numac']:<12} {int(r['n_obligations_returned']):>11} "
              f"{int(r['text_chars']):>7}  {r['picked_because']}")

    est_in = (picks["text_chars"].sum() + 16_047 * len(picks)) / 3.5
    est_out = picks["n_obligations_returned"].sum() * 400
    print(f"\nrough cost: ${est_in/1e6*5 + est_out/1e6*25:.2f} for these six; "
          f"a full 246-document run is ~$28")
    print("\n" + "-" * 70)

    ex = ObligationExtractor(model=MODEL, ledger_path=SMOKE_LEDGER)
    try:
        records = ex.run(work)
    except AccountError:
        raise SystemExit(
            "\nStopped on an account error — nothing above is a code problem.\n"
            "Check the key in .env and the balance at "
            "https://openrouter.ai/settings/credits, then re-run; completed\n"
            "documents are already in the ledger and will not be repeated.")

    records = records[records["numac"].astype(str).isin(picks["numac"])]
    records["numac"] = records["numac"].astype(str)
    print("-" * 70 + "\n")

    if records["error"].notna().any():
        print("ERRORS — investigate before the full run:")
        for _, r in records[records["error"].notna()].iterrows():
            print(f"  {r['numac']}: {r['error'][:160]}")
        print()

    b = baseline.set_index("numac")
    print(f"{'numac':<12} {'obl':>12} {'kept':>10} {'quote-rej':>18} {'truncated?':>11}")
    print(f"{'':12} {'opus/mist':>12} {'opus/mist':>10} {'opus/mist':>18}")
    for _, r in records.sort_values("numac").iterrows():
        m = b.loc[r["numac"]]
        rej = (f"{r['n_quotes_rejected']}/{r['n_obligations_returned']} vs "
               f"{int(m['n_quotes_rejected'])}/{int(m['n_obligations_returned'])}")
        print(f"{r['numac']:<12} "
              f"{str(r['n_obligations_returned']) + '/' + str(int(m['n_obligations_returned'])):>12} "
              f"{str(r['n_obligations_kept']) + '/' + str(int(m['n_obligations_kept'])):>10} "
              f"{rej:>18} {str(bool(r['text_truncated'])):>11}")

    ok = records[records["error"].isna()]
    if len(ok):
        ret, rej = ok["n_obligations_returned"].sum(), ok["n_quotes_rejected"].sum()
        mret = b.loc[ok["numac"], "n_obligations_returned"].sum()
        mrej = b.loc[ok["numac"], "n_quotes_rejected"].sum()
        print(f"\n{'':12} Opus 4.8    Mistral 3.5")
        print(f"returned    {ret:>8}    {mret:>11}")
        print(f"quote-rej   {rej/ret if ret else 0:>7.1%}    {mrej/mret if mret else 0:>10.1%}")
        print(f"contradict. {int(ok['n_contradictions'].sum()):>8}    "
              f"{int(b.loc[ok['numac'], 'n_contradictions'].sum()):>11}")

        v = scm_verdict(ok)
        print(f"\nverdicts: {int(v['ab'].sum())}/{len(v)} acts impose AB "
              f"({int(v['n_ab_obligations'].sum())} qualifying obligations)")

    print("\nWhat to check before committing to the full run:")
    print("  - errors      : any at all, especially truncation on the dense documents")
    print("  - quote-rej   : materially above Mistral's 12.3% means the prompt's")
    print("                  verbatim rule is landing differently on Opus")
    print("  - empty doc   : should still return 0 obligations, not invented ones")
    print(f"  - spot-check  : read the quotes in {SMOKE_LEDGER.name} against the acts")


if __name__ == "__main__":
    main()
