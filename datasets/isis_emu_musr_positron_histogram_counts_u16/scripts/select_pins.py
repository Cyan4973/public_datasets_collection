#!/usr/bin/env python3
"""Turn ICAT projection pages (see discover.sh) into scripts/pins.tsv.

Rule (deterministic given the pages):
  * keep EMU run files named EMUnnnnnnnn.nxs_v2 with a DOI and
    fileSize <= MAX_SIZE (1.5 MB); larger files are almost all multi-period
    runs (e.g. [8, 96, 2048] at ~2 MB), which the recipe excludes anyway;
  * group them by ICAT investigation (RB number + visit id);
  * rank the files of one investigation by (fileSize descending, datafile id):
    for one fixed [1, 96, 2048] histogram the deflated size grows with the
    number of counts, so larger files are higher-statistics runs;
  * keep the top KEEP = 12 as ordered fall-backs. download.sh / build take
    the first 2 admissible, sufficiently separated runs per investigation.
Every investigation is pinned (no sub-sampling): 187 at discovery time.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re

KEEP = 12
MAX_SIZE = 1_500_000
NAME = re.compile(r"^EMU(\d{8})\.nxs_v2$")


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
    inv: dict[tuple[str, str], list] = {}
    n_ok = 0
    for r in rows:
        dfid, name, size, ctime, desc, rb, visit, doi, title, rel = r
        if not (NAME.match(name) and doi and size <= MAX_SIZE):
            continue
        n_ok += 1
        inv.setdefault((rb, clean(visit)), []).append(r)
    keys = sorted(inv, key=lambda k: (len(k[0]), k[0], k[1]))
    n_pin = 0
    with open(a.out, "w") as fh:
        fh.write("investigation\tvisit\trank\tdatafile_id\tname\trun\tsize_bytes\tcreate_time\tdoi\t"
                 "release_date\ttitle\n")
        for key in keys:
            rb, visit = key
            cands = sorted(inv[key], key=lambda r: (-r[2], r[0]))
            for k, r in enumerate(cands[:KEEP]):
                dfid, name, size, ctime, desc, rb_, visit_, doi, title, rel = r
                run = int(NAME.match(name).group(1))
                fh.write("\t".join([rb, visit, str(k), str(dfid), name, str(run), str(size), clean(ctime),
                                    clean(doi), clean(rel), clean(title)]) + "\n")
                n_pin += 1
    print(f"{len(rows)} rows, {n_ok} eligible files, {len(keys)} investigations, {n_pin} pinned -> {a.out}")


if __name__ == "__main__":
    main()
