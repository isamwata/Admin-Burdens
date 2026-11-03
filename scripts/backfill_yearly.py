"""
Backfill historical Belgian Staatsblad documents into law_chunks.

Fires one monthly scrape+predict+embed job at a time via the Cloud Run API.
Waits for each month to fully complete (scrape → predict → embed → store) before
starting the next month. Runs from June 1997 to today by default.

Usage:
    python scripts/backfill_yearly.py
    python scripts/backfill_yearly.py --start 1997-06 --end 2000-12
    python scripts/backfill_yearly.py --dry-run
"""

import argparse
import calendar
import sys
import time
from datetime import date

import requests

# ── Config ────────────────────────────────────────────────────────────────────

BASE_URL = "https://admin-burdens-whgliylcya-ew.a.run.app"

ALL_DOC_TYPES = [
    "Koninklijk besluit",
    "Ministerieel besluit",
    "Wet",
    "Decreet",
    "Besluit",
    "Ordonnantie",
    "Verordening",
    "Omzendbrief",
    "Circulaire",
    "Bericht",
    "Beschikking",
    "Financiewet",
    "Programmawet",
    "Reglement",
    "Verdrag",
    "Samenwerkingsakkoord",
    "Beroepsverenigingen",
]

POLL_INTERVAL_SEC = 30
JOB_TIMEOUT_SEC   = 2 * 3600  # 2 hours per month should be plenty


# ── Helpers ───────────────────────────────────────────────────────────────────

def months_between(start: date, end: date):
    """Yield (first_day, last_day) tuples for each month from start to end inclusive."""
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        first = date(y, m, 1)
        last  = date(y, m, calendar.monthrange(y, m)[1])
        # Clamp to requested window
        yield max(first, start), min(last, end)
        m += 1
        if m > 12:
            m = 1
            y += 1


def start_scrape(start: date, end: date, doc_types: list) -> str:
    payload = {
        "start_date": str(start),
        "end_date":   str(end),
        "doc_types":  doc_types,
    }
    for attempt in range(1, 6):
        try:
            resp = requests.post(f"{BASE_URL}/api/scrape", json=payload, timeout=30)
            resp.raise_for_status()
            return resp.json()["job_id"]
        except Exception as e:
            if attempt == 5:
                raise
            print(f"    ⚠️  scrape attempt {attempt}/5 failed ({e}), retrying in 30s…", flush=True)
            time.sleep(30)


def get_job(job_id: str) -> dict:
    for attempt in range(1, 4):
        try:
            resp = requests.get(f"{BASE_URL}/api/jobs/{job_id}", timeout=15)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            if attempt == 3:
                raise
            time.sleep(10)


def wait_for_job(job_id: str, label: str) -> dict:
    """Poll until status is 'done' or 'error'. Returns final job dict."""
    deadline = time.time() + JOB_TIMEOUT_SEC
    last_text = ""
    while time.time() < deadline:
        job    = get_job(job_id)
        status = job.get("status", "?")
        text   = job.get("progress_text", "")

        if text != last_text:
            print(f"    [{label}] {status} — {text}", flush=True)
            last_text = text

        if status == "done":
            return job
        if status == "error":
            raise RuntimeError(f"Job {job_id} failed: {job.get('error')}")

        time.sleep(POLL_INTERVAL_SEC)

    raise TimeoutError(f"Job {job_id} ({label}) exceeded {JOB_TIMEOUT_SEC}s timeout")


def run_month(start: date, end: date, dry_run: bool = False):
    label = f"{start.strftime('%Y-%m')} ({start} → {end})"

    print(f"\n{'='*60}")
    print(f"  {label}")
    print(f"{'='*60}")

    if dry_run:
        print(f"  [dry-run] Would POST /api/scrape {start} → {end}, {len(ALL_DOC_TYPES)} doc types")
        return

    # 1. Start scrape
    print(f"  Starting scrape…", flush=True)
    scrape_id = start_scrape(start, end, ALL_DOC_TYPES)
    print(f"  Scrape job ID: {scrape_id}")

    # 2. Wait for scrape (which auto-triggers predict+embed inline)
    final = wait_for_job(scrape_id, label)
    print(f"  Scrape done — {final.get('count', '?')} documents")

    # 3. Wait for the predict/embed/store job spawned by the scrape
    predict_id = final.get("predict_job_id")
    if predict_id:
        print(f"  Predict/embed job ID: {predict_id}")
        pred_final = wait_for_job(predict_id, f"{label} predict+embed")
        print(f"  Stored — {pred_final.get('progress_text', '')}")
    else:
        print(f"  Predict completed inline (no separate job ID)")

    print(f"  {label} complete. ✅", flush=True)


# ── Main ──────────────────────────────────────────────────────────────────────

def parse_ym(value: str) -> date:
    """Parse 'YYYY-MM' into the first day of that month."""
    try:
        y, m = value.split("-")
        return date(int(y), int(m), 1)
    except Exception:
        raise argparse.ArgumentTypeError(f"Expected YYYY-MM, got: {value!r}")


def main():
    today = date.today()

    parser = argparse.ArgumentParser(description="Backfill Staatsblad docs month by month")
    parser.add_argument(
        "--start", type=parse_ym, default=date(1997, 6, 1),
        metavar="YYYY-MM",
        help="First month to process (default: 1997-06, when ejustice went online)",
    )
    parser.add_argument(
        "--end", type=parse_ym,
        default=date(today.year, today.month, 1),
        metavar="YYYY-MM",
        help="Last month to process (default: current month)",
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="Print plan without calling the API")
    args = parser.parse_args()

    # Build full month list
    window_end = date(
        args.end.year, args.end.month,
        calendar.monthrange(args.end.year, args.end.month)[1]
    )
    months = list(months_between(args.start, window_end))

    print(f"Backfill plan: {len(months)} months  "
          f"({args.start.strftime('%Y-%m')} → {args.end.strftime('%Y-%m')})")
    print(f"Service: {BASE_URL}\n")

    failed = []
    for i, (m_start, m_end) in enumerate(months, 1):
        label = m_start.strftime("%Y-%m")
        try:
            run_month(m_start, m_end, dry_run=args.dry_run)
        except Exception as exc:
            print(f"\n  ERROR on {label}: {exc}", file=sys.stderr)
            failed.append((label, str(exc)))
            print("  Continuing with next month…\n")

        if not args.dry_run:
            print(f"  Progress: {i}/{len(months)} months processed", flush=True)

    print("\n" + "=" * 60)
    if failed:
        print(f"COMPLETED WITH ERRORS. Failed months: {[m for m, _ in failed]}")
        for month, err in failed:
            print(f"  {month}: {err}")
        sys.exit(1)
    else:
        print("ALL MONTHS COMPLETED SUCCESSFULLY.")


if __name__ == "__main__":
    main()
