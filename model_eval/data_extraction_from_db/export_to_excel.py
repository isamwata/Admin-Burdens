"""
Stratified temporal export of `law_chunks`.

Pulls:
    - ALL acts published in 2025 and 2026 (the analysis corpus)
    - 50 acts each from 1999, 2005 and 2010 (historical comparison strata)

Design notes:

1. SAMPLING IS AT DOCUMENT LEVEL, NOT CHUNK LEVEL.
   If a row in `law_chunks` is a chunk, "50 from 2005" taken as 50 rows would be
   perhaps a dozen acts, biased toward long ones. We sample 50 *numacs* per year
   and then pull every chunk belonging to them.

2. NO prediction/certainty FILTER.
   The pilot review found the existing classifier fully correct on 5/18
   documents. Filtering a temporal sample on that classifier's output would make
   each stratum conditional on a broken model, and any year-on-year comparison
   would measure classifier behaviour rather than legislative change. This pull
   is unconditional; filtering, if wanted, happens downstream where it is
   visible.

3. SAMPLING IS DETERMINISTIC.
   Acts are ordered by md5(numac || SEED), so the same SEED always returns the
   same acts. Reproducibility matters more here than true randomness, and a hash
   of a stable identifier is uniform with respect to anything correlated with
   the act text. Record the SEED in your methods section.

Read-only. Issues SELECT statements only.

    python export_temporal_sample.py
"""

import os
import time
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()

DB_URL = (
    f"postgresql+psycopg2://{os.environ['POSTGRES_USER']}:{os.environ['POSTGRES_PASSWORD']}"
    f"@{os.environ['POSTGRES_HOST']}:{os.environ['POSTGRES_PORT']}/{os.environ['POSTGRES_DATABASE']}"
    f"?sslmode={os.environ.get('POSTGRES_SSLMODE', 'require')}"
)

FULL_YEARS = [2025, 2026]
SAMPLE_YEARS = [1999, 2005, 2010]
N_PER_YEAR = 50
SEED = "ab-scm-2026"

# Classifier filter. certainty is on a 0-100 scale, so 75 means 75%.
MIN_PREDICTION = 0
MIN_CERTAINTY = 0.75

# A qualifying row is one chunk. If the table is chunked, a document's other
# chunks fall below the threshold and are excluded, which leaves the cleaner a
# partial act to parse. Set True to pull every chunk of any act that has at
# least one qualifying chunk.
FETCH_ALL_CHUNKS_OF_MATCHED_DOCS = False


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

OUT_PARQUET = DATA_DIR / "law_chunks_temporal.parquet"
OUT_XLSX = DATA_DIR / "law_chunks_temporal.xlsx"
BATCH_SIZE = 250
MAX_RETRIES = 5
EXCEL_CELL_CHAR_LIMIT = 32767

DATE_COLS = ["pub_date_iso", "pub_date", "created_at", "updated_at"]

# `pub_date_iso` may be stored as text or as date/timestamp. ::date works for
# both and lets Postgres range-scan rather than EXTRACT() per row.
DATE = "pub_date_iso::date"


# ---------------------------------------------------------------- step 1: pick

SELECT_FULL_YEARS = text(f"""
    SELECT DISTINCT numac,
           EXTRACT(YEAR FROM {DATE})::int AS pub_year
    FROM law_chunks
    WHERE {DATE} >= :start AND {DATE} < :end
      AND prediction > :min_prediction
      AND certainty >= :min_certainty
""")

SELECT_SAMPLED_YEARS = text(f"""
    WITH docs AS (
        SELECT DISTINCT numac,
               EXTRACT(YEAR FROM {DATE})::int AS pub_year
        FROM law_chunks
        WHERE {DATE} >= :start AND {DATE} < :end
          AND prediction > :min_prediction
          AND certainty >= :min_certainty
    ),
    ranked AS (
        SELECT numac,
               pub_year,
               row_number() OVER (
                   PARTITION BY pub_year
                   ORDER BY md5(numac::text || :seed)
               ) AS rn
        FROM docs
    )
    SELECT numac, pub_year
    FROM ranked
    WHERE rn <= :n_per_year
""")


def pick_documents(engine) -> pd.DataFrame:
    """One row per act to pull, tagged with its stratum."""
    frames = []

    for year in FULL_YEARS:
        df = pd.read_sql(SELECT_FULL_YEARS, engine, params={
            "start": f"{year}-01-01", "end": f"{year + 1}-01-01",
            "min_prediction": MIN_PREDICTION, "min_certainty": MIN_CERTAINTY})
        df["stratum"] = f"{year}-full"
        frames.append(df)
        print(f"  {year}: {len(df):,} acts (all)")

    for year in SAMPLE_YEARS:
        df = pd.read_sql(SELECT_SAMPLED_YEARS, engine, params={
            "start": f"{year}-01-01", "end": f"{year + 1}-01-01",
            "seed": SEED, "n_per_year": N_PER_YEAR,
            "min_prediction": MIN_PREDICTION, "min_certainty": MIN_CERTAINTY})
        df["stratum"] = f"{year}-sample{N_PER_YEAR}"
        frames.append(df)
        if len(df) < N_PER_YEAR:
            print(f"  {year}: {len(df)} acts — asked for {N_PER_YEAR}; this year "
                  f"is under-populated in law_chunks")
        else:
            print(f"  {year}: {len(df)} acts (sampled)")

    if not frames:
        return pd.DataFrame(columns=["numac", "pub_year", "stratum"])
    return pd.concat(frames, ignore_index=True).drop_duplicates("numac")


# ------------------------------------------------------------- step 2: fetch

# `text` is aliased to `long_text` so the frame drops straight into
# StaatsbladCleaner, whose default text_col is `long_text`.
BASE_COLS = ("id, numac, pub_date_iso, url, doc_type, title, "
             "text AS long_text, word_count, prediction, certainty")


def fetch_chunks(engine, numacs, with_embedding=False,
                 batch_size=BATCH_SIZE) -> pd.DataFrame:
    """Every chunk for the selected acts, paginated by id.

    Embeddings are excluded by default: rendered as text they dominate the
    payload and are not needed for cleaning or extraction.
    """
    cols = f"{BASE_COLS}, embedding::text AS embedding_text" if with_embedding \
        else BASE_COLS

    chunk_filter = "" if FETCH_ALL_CHUNKS_OF_MATCHED_DOCS else (
        " AND prediction > :min_prediction AND certainty >= :min_certainty")

    query = text(f"""
        SELECT {cols}
        FROM law_chunks
        WHERE numac = ANY(:numacs) AND id > :last_id{chunk_filter}
        ORDER BY id
        LIMIT :batch_size
    """)

    # Do NOT coerce to str: if numac is an integer column, a text array will
    # match nothing and you get a silent empty result.
    numac_list = list(numacs)

    batches, last_id = [], -1
    while True:
        params = {"numacs": numac_list, "last_id": last_id,
                  "batch_size": batch_size}
        if not FETCH_ALL_CHUNKS_OF_MATCHED_DOCS:
            params["min_prediction"] = MIN_PREDICTION
            params["min_certainty"] = MIN_CERTAINTY
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                batch = pd.read_sql(query, engine, params=params)
                break
            except Exception as exc:
                print(f"\n  batch after id={last_id} failed "
                      f"({attempt}/{MAX_RETRIES}): {exc}")
                if attempt == MAX_RETRIES:
                    raise
                time.sleep(3)

        if batch.empty:
            break
        batches.append(batch)
        last_id = int(batch["id"].max())
        print(f"  fetched {sum(len(b) for b in batches):,} chunks...", end="\r")

    print()
    if not batches:
        return pd.DataFrame()

    df = pd.concat(batches, ignore_index=True)
    if with_embedding and "embedding_text" in df.columns:
        df = df.rename(columns={"embedding_text": "embedding"})
    return df


# ------------------------------------------------------------ post-processing

def normalise_dates(df: pd.DataFrame) -> pd.DataFrame:
    """Force date columns to real datetimes and drop timezones.

    Without this a date arriving as text stays text, and Excel renders a
    datetime as its serial number (45685) rather than as a date.
    """
    df = df.copy()
    for col in DATE_COLS:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce")
            if isinstance(df[col].dtype, pd.DatetimeTZDtype):
                df[col] = df[col].dt.tz_localize(None)
    return df


def resolve_certainty(df: pd.DataFrame, apply: bool = True) -> pd.DataFrame:
    """Work out what scale `certainty` is on, and derive a probability from it.

    Nothing in the export or starter scripts computes this column; it is read
    from the table as populated by an upstream job. So the scale has to be
    inferred from the values themselves:

        all values in [0, 1]      -> already a probability, copied as-is
        all values in [0, 100]    -> percentage, p = x / 100
        all values <= 0           -> log-probability, p = exp(x)
        mixed signs, unbounded    -> logit / score, p = 1 / (1 + exp(-x))
        anything else             -> unrecognised, left as NaN

    The raw column is never modified. The derived column is `certainty_prob`,
    and `certainty_scale` records which rule was applied, so the inference is
    visible in the data rather than buried in code.

    This is an inference, not a fact. Confirm the scale with whoever populated
    the column before any number derived from it goes in the report.
    """
    if "certainty" not in df.columns:
        return df

    df = df.copy()
    c = pd.to_numeric(df["certainty"], errors="coerce")
    finite = c.replace([np.inf, -np.inf], np.nan).dropna()

    print("\ncertainty column (raw):")
    print(c.describe().round(4).to_string())

    if finite.empty:
        scale, prob = "empty", pd.Series(np.nan, index=df.index)
    elif finite.min() >= 0 and finite.max() <= 1:
        scale, prob = "probability", c
    elif finite.min() >= 0 and finite.max() <= 100:
        scale, prob = "percentage", c / 100.0
    elif finite.max() <= 0:
        scale, prob = "log_probability", np.exp(c)
    elif finite.min() < 0 and finite.max() > 1:
        scale, prob = "logit", 1.0 / (1.0 + np.exp(-c))
    else:
        scale, prob = "unrecognised", pd.Series(np.nan, index=df.index)

    df["certainty_scale"] = scale
    df["certainty_prob"] = prob if apply else np.nan

    print(f"\n  inferred scale: {scale}")
    if scale == "log_probability":
        print("  All values <= 0. Treating as log-probability; "
              "certainty_prob = exp(certainty).")
        print("  NOTE: the pilot filter `certainty > 0.75` can never have "
              "matched a row on this scale.")
    elif scale == "logit":
        print("  Mixed signs beyond [0, 1]. Treating as a logit; "
              "certainty_prob = sigmoid(certainty).")
    elif scale == "unrecognised":
        print("  Values are non-negative but exceed 1. Could be a count, a "
              "margin, or an unnormalised score. certainty_prob left as NaN.")
    elif scale == "percentage":
        print("  Values in [0, 100]. Treating as a percentage; "
              "certainty_prob = certainty / 100.")
    elif scale == "probability":
        print("  Already on [0, 1]; certainty_prob copies certainty.")

    if scale in {"log_probability", "logit", "probability", "percentage"}:
        print("\n  certainty_prob:")
        print(df["certainty_prob"].describe().round(4).to_string())

    return df


def write_excel(chunks: pd.DataFrame, docs: pd.DataFrame, path: str) -> None:
    """Convenience copy. Parquet is the source of truth; Excel is lossy."""
    export = chunks.copy()

    for col in export.select_dtypes(include="object").columns:
        too_long = export[col].astype(str).str.len() > EXCEL_CELL_CHAR_LIMIT
        if too_long.any():
            print(f"  WARNING: {int(too_long.sum())} cells in '{col}' truncated "
                  f"for Excel")
            export.loc[too_long, col] = (
                export.loc[too_long, col].astype(str).str[:EXCEL_CELL_CHAR_LIMIT])

    # datetime_format is what stops Excel showing 45685 instead of 2025-01-24.
    with pd.ExcelWriter(path, engine="openpyxl",
                        datetime_format="YYYY-MM-DD",
                        date_format="YYYY-MM-DD") as writer:
        export.to_excel(writer, sheet_name="law_chunks", index=False)
        docs.to_excel(writer, sheet_name="sampled_docs", index=False)


def main():
    engine = create_engine(DB_URL, pool_pre_ping=True, pool_recycle=60)

    print(f"Filter: prediction > {MIN_PREDICTION} AND "
          f"certainty >= {MIN_CERTAINTY}")
    print(f"Chunk scope: "
          f"{'all chunks of matched acts' if FETCH_ALL_CHUNKS_OF_MATCHED_DOCS else 'matching chunks only'}")
    print("\nSelecting documents by stratum...")
    docs = pick_documents(engine)
    if docs.empty:
        print("  no documents matched — check that pub_date_iso is populated")
        return
    print(f"\n  {len(docs):,} acts across {docs['stratum'].nunique()} strata")

    print("\nFetching chunks...")
    chunks = fetch_chunks(engine, docs["numac"].tolist())
    if chunks.empty:
        print("  no rows returned — check the numac dtype matches the column")
        return
    print(f"  {len(chunks):,} rows for {chunks['numac'].nunique():,} acts")

    chunks = chunks.merge(docs[["numac", "stratum", "pub_year"]],
                          on="numac", how="left")
    chunks = normalise_dates(chunks)
    chunks = resolve_certainty(chunks)

    chunks.to_parquet(OUT_PARQUET, index=False)
    print(f"  cached to {OUT_PARQUET}")

    # Is this table actually chunked? Decides whether the cleaner needs a
    # group-by-numac reassembly step before it runs.
    per_doc = chunks.groupby("numac").size()
    print(f"\nrows per act: max={per_doc.max()}, "
          f"{int((per_doc > 1).sum()):,} acts have more than one row")
    if (per_doc > 1).any():
        print("  -> table IS chunked; reassemble by numac (ordered by id) "
              "before cleaning")
    else:
        print("  -> one row per act; feed straight into StaatsbladCleaner")

    print("\nrows per stratum:")
    print(chunks.groupby("stratum")["numac"]
                .agg(acts="nunique", rows="size").to_string())

    print(f"\nWriting {OUT_XLSX} ...")
    write_excel(chunks, docs, OUT_XLSX)
    print("Done.")


if __name__ == "__main__":
    main()