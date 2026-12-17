#!/usr/bin/env python3
"""Turn ICAT projection pages (see discover.sh) into scripts/pins.tsv.

Rule (deterministic given the pages):
  * group candidate run files by investigation (RB number, ``i.name``);
  * rank the files of one investigation by (description contains "TRANS",
    |fileSize - 15 MB|, datafile id) so scattering runs of ~15 MB come first
    and transmission runs last; keep the top 3 as ordered fall-backs;
  * sort investigations by RB number and take N_INV = 72 evenly spaced ones.
"""
from __future__ import annotations

import argparse
import glob
import json
import os

N_INV = 72
KEEP = 3
TARGET = 15_000_000


def clean(s) -> str:
    return " ".join(str(s or "").replace("\t", " ").split())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows = []
    for p in sorted(glob.glob(os.path.join(a.pages, "page_*.json"))):
        rows += json.load(open(p))
    inv: dict[str, list] = {}
    for r in rows:
        dfid, name, size, ctime, desc, rb, visit, doi, title, rel = r
        if not (name.startswith("SANS2D") and name.endswith(".nxs") and doi):
            continue
        inv.setdefault(rb, []).append(r)
    keys = sorted(inv, key=lambda k: (len(k), k))
    m = len(keys)
    if m < N_INV:
        pick = keys
    else:
        pick = [keys[round(i * (m - 1) / (N_INV - 1))] for i in range(N_INV)]
    with open(a.out, "w") as fh:
        fh.write("investigation\trank\tdatafile_id\tname\tsize_bytes\tcreate_time\tdoi\tvisit\trelease_date\tdescription\ttitle\n")
        for rb in pick:
            cands = sorted(inv[rb], key=lambda r: ("TRANS" in (r[4] or "").upper(), abs(r[2] - TARGET), r[0]))
            for k, r in enumerate(cands[:KEEP]):
                dfid, name, size, ctime, desc, rb_, visit, doi, title, rel = r
                fh.write("\t".join([rb, str(k), str(dfid), name, str(size), clean(ctime), clean(doi),
                                    clean(visit), clean(rel), clean(desc), clean(title)]) + "\n")
    print(f"{len(rows)} rows, {m} investigations, {len(pick)} pinned -> {a.out}")


if __name__ == "__main__":
    main()
