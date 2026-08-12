"""Full extraction of the 2025-2026 analysis corpus with Claude Opus 4.8.

    python -u run_full_extraction.py          # -u so the log updates live

Scope is the 246 documents in the `2025-full` and `2026-full` strata — the same
set the Mistral baseline covers, so the two runs are directly comparable. The
150 documents in the 1999/2005/2010 historical strata are deliberately NOT
extracted here; that is a separate decision with its own cost.

The cleaned corpus carries no `stratum` column (StaatsbladCleaner drops it), so
the selection is made by joining back to the raw export on `numac`.

Safe to re-run. The ledger is append-only and only successful records count as
done, so an interrupted or aborted run resumes exactly where it stopped and
reprocesses nothing. If it stops on an AccountError, fix the account and start
it again — nothing is lost.

The ledger path is NEW and deliberately not the Mistral one: pointing this at
extraction_ledger_mistral_run2.jsonl would skip every document as already done
and destroy the model comparison by mixing two models in one file.
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from ab_extractor import (AccountError, ObligationExtractor, scm_verdict,
                          write_analysis_workbook)

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"

# Defaults run Opus. Pass --model/--ledger to run a second model over the same
# corpus and the same prompt, which is the only way the two are comparable: a
# model comparison made across a prompt change measures both at once.
MODEL = "anthropic/claude-opus-4.8"
LEDGER = DATA / "extraction_ledger_opus48.jsonl"
WORKBOOK = DATA / "ab_analysis_opus48.xlsx"
CORPUS = DATA / "cleaned_law_chunks_temporal.parquet"
RAW = DATA / "law_chunks_temporal.parquet"
STRATA = ["2025-full", "2026-full"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--ledger", default=str(LEDGER), type=Path)
    ap.add_argument("--workbook", default=str(WORKBOOK), type=Path)
    a = ap.parse_args()
    model, ledger, workbook = a.model, Path(a.ledger), Path(a.workbook)

    clean = pd.read_parquet(CORPUS)
    clean["numac"] = clean["numac"].astype(str)

    raw = pd.read_parquet(RAW)
    raw["numac"] = raw["numac"].astype(str)
    keep = set(raw.loc[raw["stratum"].isin(STRATA), "numac"])
    work = clean[clean["numac"].isin(keep)]

    started = time.time()
    print(f"started : {datetime.now():%Y-%m-%d %H:%M:%S}")
    print(f"model   : {model}")
    print(f"ledger  : {ledger}")
    print(f"scope   : {' + '.join(STRATA)} -> {len(work)} of {len(clean)} documents")
    print(f"\ndisposition (advisory only — every document is sent):")
    print(work["disposition"].value_counts().to_string())
    print("\n" + "=" * 70, flush=True)

    ex = ObligationExtractor(model=model, ledger_path=ledger)
    try:
        ex.run(work)
    except AccountError:
        print("\nRun stopped on an account error. Completed documents are in the "
              "ledger;\nfix the account and re-run this script to continue.",
              flush=True)
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("\nInterrupted. Completed documents are in the ledger; "
              "re-run to continue.", flush=True)
        raise SystemExit(130)

    # Report on this run's scope only — the ledger may hold more if it was
    # resumed or reused.
    records = ex.load_ledger()
    records["numac"] = records["numac"].astype(str)
    records = records[records["numac"].isin(work["numac"])]

    elapsed = timedelta(seconds=int(time.time() - started))
    print("=" * 70)
    print(f"\nfinished: {datetime.now():%Y-%m-%d %H:%M:%S}  (elapsed {elapsed})")

    n_err = int(records["error"].notna().sum())
    ret = int(records["n_obligations_returned"].fillna(0).sum())
    kept = int(records["n_obligations_kept"].fillna(0).sum())
    rej = int(records["n_quotes_rejected"].fillna(0).sum())
    print(f"\ndocuments      {len(records)}   errors {n_err}")
    print(f"obligations    returned {ret}   kept {kept}   "
          f"quote-rejected {rej} ({rej/ret if ret else 0:.1%})")
    print(f"contradictions {int(records['n_contradictions'].fillna(0).sum())}   "
          f"fields coerced {int(records['n_fields_coerced'].fillna(0).sum())}")

    verdicts = scm_verdict(records)
    ok = verdicts[verdicts["ab"].notna()]
    print(f"\nacts imposing AB   {int(ok['ab'].sum())}/{len(ok)} ({ok['ab'].mean():.0%})")
    print(f"  business         {int(ok['ab_business'].sum())}")
    print(f"  citizen          {int(ok['ab_citizen'].sum())}")
    print(f"qualifying obligations {int(ok['n_ab_obligations'].sum())}")
    print(f"flagged for review     {int(verdicts['needs_review'].sum())}")


    write_analysis_workbook(clean[clean["numac"].isin(work["numac"])],
                            records, verdicts, path=workbook)


if __name__ == "__main__":
    main()
