"""Regulatory Burden Synthesis Taxonomy — loader.

Reads `Taxonomie_Synthese_EN.xlsx` so the codes used by the pipeline are the
ones in your taxonomy, not a copy that drifts.

    from ab_taxonomy import Taxonomy
    tax = Taxonomy.load("Taxonomie_Synthese_EN.xlsx")
    tax.io_ids                 # ['IO-01', ..., 'IO-oth']
    tax.io_name("IO-06")       # 'Periodic reports'
    tax.cost_categories        # {'1.1': 'Administrative burdens (AB)', ...}
    tax.action_minutes("AH-6.4")

Three sheets matter downstream:

  04. Information Obligations -> the 19 IO types. This is what the model
      classifies into, and it is the level at which AB is decided.
  05. AH - Master             -> 47 administrative actions grouped into 11
      phases, each linked to the IO types it typically serves.
  06. AH - Duration + 07. Standard Rates -> DAV standard times and hourly
      rates. Not used for the AB decision; these are the P in P x Q.

Note 1.1 vs 1.2 in sheet 03: administrative burden covers INFORMATION
obligations only. Behavioural requirements are substantive compliance costs
(1.2) and are explicitly NOT AB. That distinction is the one the pilot review
kept flagging, so the model is asked for the cost category directly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

SHEET_TYPES = "03. Regulatory Burden - Types"
SHEET_IO = "04. Information Obligations"
SHEET_AA = "05. AH - Master"
SHEET_DUR = "06. AH - Duration"
SHEET_RATES = "07. Standard Rates"


@dataclass
class Taxonomy:
    io: pd.DataFrame = field(default_factory=pd.DataFrame)
    actions: pd.DataFrame = field(default_factory=pd.DataFrame)
    costs: pd.DataFrame = field(default_factory=pd.DataFrame)
    durations: pd.DataFrame = field(default_factory=pd.DataFrame)
    rates: pd.DataFrame = field(default_factory=pd.DataFrame)

    # ---------------- loading ----------------------------------------------

    @classmethod
    def load(cls, path: str | Path) -> "Taxonomy":
        path = Path(path)

        io = cls._read(path, SHEET_IO, id_col=0, id_pat=r"^IO-(?:\d|sub|oth)",
                       expect_headers={0: "IO-ID", 1: "Cluster",
                                       2: "IO name", 3: "Description",
                                       4: "Typical examples"})
        io = io.rename(columns={0: "io_id", 1: "cluster", 2: "io_name",
                                3: "description", 4: "examples"})
        # The sheet repeats a short overview block lower down; keep the first,
        # richer definition for each id.
        io = io.drop_duplicates("io_id", keep="first")
        io["io_name_short"] = io["io_name"].str.split("/").str[0].str.strip()

        aa = cls._read(path, SHEET_AA, id_col=0, id_pat=r"^AH-",
                       expect_headers={0: "AA-ID", 1: "Phase",
                                       2: "Action (NL)", 3: "Action (EN)",
                                       4: "Description", 5: "IO link",
                                       6: "Target group",
                                       7: "Standardised"})
        aa = aa.rename(columns={0: "aa_id", 1: "phase", 2: "action_nl",
                                3: "action_en", 4: "description",
                                5: "io_link", 6: "target_group",
                                7: "standardised"})

        costs = cls._read(path, SHEET_TYPES, id_col=0, id_pat=r"^\d$",
                          expect_headers={0: "Level", 1: "Main category",
                                          2: "Subcategory", 3: "Sub-sub",
                                          4: "Definition"})
        costs = costs.rename(columns={0: "level", 1: "main", 2: "sub",
                                      3: "subsub", 4: "definition"})

        dur = cls._read(path, SHEET_DUR, id_col=0, id_pat=r"^AH-",
                        expect_headers={0: "AA-ID", 1: "Action",
                                        2: "min", 3: "OOP", 4: "Comment"})
        dur = dur.rename(columns={0: "aa_id", 1: "action", 2: "minutes",
                                  3: "oop_eur", 4: "comment"})
        dur["minutes"] = pd.to_numeric(dur["minutes"], errors="coerce")

        rates = pd.read_excel(path, sheet_name=SHEET_RATES, header=None)

        return cls(io=io, actions=aa, costs=costs, durations=dur, rates=rates)

    @staticmethod
    def _read(path: Path, sheet: str, id_col: int, id_pat: str,
              expect_headers: dict[int, str] | None = None) -> pd.DataFrame:
        """Pull the data rows out of a sheet with banner rows above the header.

        Columns are addressed positionally, because the sheets carry banner
        rows above the real header and no stable machine-readable names. That
        works until someone inserts a column in the workbook, at which point
        every field silently shifts by one and the pipeline keeps running with
        `description` in the `io_name` slot. `expect_headers` pins the columns
        we rely on to the text actually in the header row, so a reordered
        workbook fails loudly here instead of quietly corrupting the output.
        """
        raw = pd.read_excel(path, sheet_name=sheet, header=None)
        mask = raw[id_col].astype(str).str.match(id_pat, na=False)
        data = raw[mask].reset_index(drop=True)

        if expect_headers:
            first = int(mask.values.argmax()) if mask.any() else 0
            header_row = None
            # The header is the last non-empty row above the first data row.
            for i in range(first - 1, -1, -1):
                if raw.iloc[i].notna().sum() >= 2:
                    header_row = raw.iloc[i]
                    break
            if header_row is None:
                raise ValueError(
                    f"{path.name} sheet {sheet!r}: no header row found above "
                    f"the data — the sheet layout has changed.")

            mismatches = []
            for col, expected in expect_headers.items():
                actual = str(header_row.get(col, "") or "").strip().lower()
                if expected.lower() not in actual:
                    mismatches.append(
                        f"    column {col}: expected something containing "
                        f"{expected!r}, found {actual!r}")
            if mismatches:
                raise ValueError(
                    f"{path.name} sheet {sheet!r}: column layout has changed, "
                    f"so the positional mapping would mis-assign fields.\n"
                    + "\n".join(mismatches)
                    + "\n  Fix the rename mapping in Taxonomy.load() to match "
                      "the workbook, then re-run.")
        return data

    # ---------------- accessors --------------------------------------------

    @property
    def io_ids(self) -> list[str]:
        return self.io["io_id"].tolist()

    def io_name(self, io_id: str) -> str:
        hit = self.io[self.io["io_id"] == io_id]
        return "" if hit.empty else str(hit.iloc[0]["io_name_short"])

    def io_cluster(self, io_id: str) -> str:
        hit = self.io[self.io["io_id"] == io_id]
        return "" if hit.empty else str(hit.iloc[0]["cluster"])

    @property
    def aa_ids(self) -> list[str]:
        return self.actions["aa_id"].tolist()

    def action_name(self, aa_id: str) -> str:
        hit = self.actions[self.actions["aa_id"] == aa_id]
        return "" if hit.empty else str(hit.iloc[0]["action_en"])

    def action_minutes(self, aa_id: str) -> float | None:
        hit = self.durations[self.durations["aa_id"] == aa_id]
        if hit.empty or pd.isna(hit.iloc[0]["minutes"]):
            return None
        return float(hit.iloc[0]["minutes"])

    def actions_for_io(self, io_id: str) -> list[str]:
        """Actions the taxonomy links to this IO type, plus the 'all IO' ones."""
        link = self.actions["io_link"].astype(str)
        hit = link.str.contains(re.escape(io_id), na=False) | \
            link.str.contains(r"^All IO", case=False, na=False)
        return self.actions.loc[hit, "aa_id"].tolist()

    @property
    def cost_categories(self) -> dict[str, str]:
        """Numbered cost categories, e.g. {'1.1': 'Administrative burdens (AB)'}."""
        out = {}
        for _, r in self.costs.iterrows():
            for col in ("sub", "subsub"):
                val = str(r.get(col) or "").strip()
                m = re.match(r"^(\d+(?:\.\d+)?(?:\.[a-f])?)\s+(.*)$", val)
                if m:
                    out.setdefault(m.group(1), m.group(2))
        return out

    # ---------------- prompt fragment ---------------------------------------

    def io_prompt_block(self) -> str:
        """The IO list, rendered for the extraction prompt."""
        lines = []
        for _, r in self.io.iterrows():
            desc = str(r["description"] or "").split(".")[0]
            lines.append(f"  {r['io_id']:7s} {r['io_name_short']} — {desc}.")
        return "\n".join(lines)

    def cost_prompt_block(self) -> str:
        keep = ["1.1", "1.2", "1.3", "2.1", "2.2", "2.3",
                "3.1", "3.2", "3.3", "3.4", "3.5"]
        cats = self.cost_categories
        return "\n".join(f"  {k:5s} {cats[k]}" for k in keep if k in cats)


if __name__ == "__main__":
    import sys
    tax = Taxonomy.load(sys.argv[1] if len(sys.argv) > 1
                        else "Taxonomie_Synthese_EN.xlsx")
    print(f"{len(tax.io)} IO types, {len(tax.actions)} actions, "
          f"{len(tax.cost_categories)} cost categories\n")
    print(tax.io_prompt_block())
    print()
    print(tax.cost_prompt_block())
    print()
    print("standard times (DAV):")
    for a in tax.aa_ids:
        m = tax.action_minutes(a)
        if m is not None:
            print(f"  {a:8s} {tax.action_name(a):38s} {m:6.2f} min")
