#!/usr/bin/env python3
"""Write the nominal schedule days.tsv (documentation of how it was made).

Schedule: the 1st, 11th and 21st of every month from 2022-08-01 to
2026-12-21 (159 days, the same day grid as the accepted EDB sibling
mast_jwst_edb_eps_bus_voltage_avg_f64), crossed with the seven heater-cycled
A-side HTCL panel thermistor mnemonics (1,113 mnemonic-days). Pin columns
start as '-' and are frozen from downloads/<id>/download_plan.tsv after the
first successful download.

Usage: make_days.py <out.tsv>   (refuses to overwrite pinned rows)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from edb_day import MNEMONICS  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1])
    if out.exists() and any(l.split("\t")[2] != "-" for l in out.read_text().splitlines()[1:]):
        sys.exit("refusing to overwrite a pinned days.tsv")
    rows = ["nominal_day\tmnemonic\tsource_day\trows_kept\tcsv_bytes\tcsv_sha256"]
    for year in range(2022, 2027):
        for month in range(1, 13):
            if (year, month) < (2022, 8):
                continue
            for dom in (1, 11, 21):
                day = f"{year:04d}-{month:02d}-{dom:02d}"
                for m in MNEMONICS:
                    rows.append(f"{day}\t{m}\t-\t-\t-\t-")
    out.write_text("\n".join(rows) + "\n")
    print(f"{len(rows) - 1} mnemonic-days written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
