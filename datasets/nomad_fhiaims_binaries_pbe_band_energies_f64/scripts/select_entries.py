#!/usr/bin/env python3
"""Select the pinned entry list from NOMAD entries/query pages (discover.sh).

Rule (documented in README.md):
  * mainfile == binaries_unrelaxed/pbe/really_tight/tier1/atomic_zora/8/<ZZ_El>/output.out
    (densest of the three SCF k-grid classes 2/4/8; one compound per element dir)
  * the same calculation is published as byte-identical copies in up to six
    uploads; keep the lexicographically smallest entry_id per mainfile
  * drop element dirs 08_O and 15_P: they hold the same Cd4O4 / In4P4
    calculations as 48_Cd / 49_In (verified byte-identical band energies)
Writes a TSV: element_dir, formula, entry_id, upload_id, mainfile.
"""
import json
import sys
from pathlib import Path

PREFIX = "binaries_unrelaxed/pbe/really_tight/tier1/atomic_zora/8/"
DROP_DIRS = {"08_O": "48_Cd", "15_P": "49_In"}
EXPECTED = 80


def main() -> int:
    pages_dir, out_path = Path(sys.argv[1]), Path(sys.argv[2])
    rows = []
    for page in sorted(pages_dir.glob("page_*.json")):
        rows.extend(json.loads(page.read_text())["data"])
    ids = [r["entry_id"] for r in rows]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate entry_id across pages")
    best = {}
    for r in rows:
        mf = r["mainfile"]
        if not mf.startswith(PREFIX) or not mf.endswith("/output.out"):
            continue
        parts = mf[len(PREFIX):].split("/")
        if len(parts) != 2:
            raise SystemExit(f"unexpected mainfile layout {mf}")
        version = r["results"]["method"]["simulation"]["program_version"]
        if version != "071914":
            raise SystemExit(f"unexpected program version {version} for {r['entry_id']}")
        cur = best.get(mf)
        if cur is None or r["entry_id"] < cur["entry_id"]:
            best[mf] = r
    out = []
    for mf, r in sorted(best.items()):
        el = mf[len(PREFIX):].split("/")[0]
        if el in DROP_DIRS:
            continue
        out.append((el, r["results"]["material"]["chemical_formula_reduced"], r["entry_id"], r["upload_id"], mf))
    formulas = [o[1] for o in out]
    if len(set(formulas)) != len(formulas):
        raise SystemExit("duplicate formulas remain after dedup")
    if len(out) != EXPECTED:
        raise SystemExit(f"expected {EXPECTED} compounds, got {len(out)}")
    with out_path.open("w") as fh:
        fh.write("element_dir\tformula\tentry_id\tupload_id\tmainfile\n")
        for o in out:
            fh.write("\t".join(o) + "\n")
    print(f"selected {len(out)} entries from {len(rows)} query rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
