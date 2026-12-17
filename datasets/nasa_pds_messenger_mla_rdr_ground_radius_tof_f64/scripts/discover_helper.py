#!/usr/bin/env python3
"""Build sources.tsv for the MESSENGER MLA RDR recipe from metadata fetched by discover.sh."""
import argparse
import glob
import os
import re
import sys

MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--min-bytes", type=int, required=True)
    ap.add_argument("--stride", type=int, required=True)
    ap.add_argument("--offset", type=int, required=True)
    a = ap.parse_args()

    inv = []
    for line in open(os.path.join(a.work, "inventory.csv"), encoding="ascii"):
        m = re.match(r"P,urn:nasa:pds:mess_mla_derived:data_rdr_radr:(mlascirdr\d{10})\.tab::1\.0\s*$", line)
        if not m:
            sys.exit(f"unexpected inventory line {line!r}")
        inv.append(m.group(1))
    if len(inv) != 3284 or len(set(inv)) != len(inv):
        sys.exit(f"inventory has {len(inv)} entries (expected 3284 unique)")
    inv.sort()

    md5 = {}
    for line in open(os.path.join(a.work, "md5.tab"), encoding="ascii"):
        parts = line.split()
        if len(parts) == 2:
            md5[parts[1].replace("\\", "/").lower()] = parts[0].lower()

    phase = {}
    for line in open(os.path.join(a.work, "index.tab"), encoding="ascii"):
        f = [x.strip().strip('"').strip() for x in line.split(",")]
        if len(f) >= 5 and f[1].upper().startswith("RDR_RADR/"):
            phase[f[4].lower().replace(".tab", "")] = f[2]

    sizes = {}
    paths = {}
    for p in sorted(glob.glob(os.path.join(a.work, "listings", "*.html"))):
        text = open(p, encoding="latin-1").read()
        for m in re.finditer(r'(\d+) <A HREF="[^"]*/rdr_radr/(\d{4})/([a-z]{3})/(mlascirdr\d{10})\.tab"', text):
            sizes[m.group(4)] = int(m.group(1))
            paths[m.group(4)] = (m.group(2), m.group(3))
    missing = [s for s in inv if s not in sizes]
    extra = [s for s in sizes if s not in set(inv)]
    if missing or extra:
        sys.exit(f"listing/inventory mismatch missing={missing[:5]} extra={extra[:5]}")

    population = [s for s in inv if sizes[s] >= a.min_bytes]
    selected = population[a.offset::a.stride]
    rows = []
    for s in selected:
        y, mon = paths[s]
        size = sizes[s]
        if size % 230 != 0:
            sys.exit(f"{s}.tab size {size} not a multiple of 230")
        # product name encodes yymmddhhmm; directory must agree
        if y[2:] != s[9:11] or MONTHS[int(s[11:13]) - 1] != mon:
            sys.exit(f"{s} in unexpected directory {y}/{mon}")
        tm = md5.get(f"rdr_radr/{y}/{mon}/{s}.tab")
        lm = md5.get(f"rdr_radr/{y}/{mon}/{s}.lbl")
        ph = phase.get(s)
        if not tm or not lm or not ph:
            sys.exit(f"{s}: missing md5 or index entry")
        if not ph.startswith("MERCURY ORBIT"):
            sys.exit(f"{s}: non-orbital phase {ph!r}")
        rows.append((s, y, mon, size, tm, size // 230 - 1, lm, ph.replace(" ", "_")))

    with open(a.out, "w", encoding="ascii") as fh:
        fh.write("stem\tyear\tmonth\ttab_bytes\ttab_md5\trows\tlbl_md5\tmission_phase\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")
    total = sum(r[3] for r in rows)
    print(f"inventory={len(inv)} population_ge_{a.min_bytes}={len(population)} selected={len(rows)} "
          f"tab_bytes={total} first={rows[0][0]} last={rows[-1][0]}")


if __name__ == "__main__":
    main()
