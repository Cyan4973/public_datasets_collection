#!/usr/bin/env python3
"""Freeze the Roadmap 18-state ChromHMM selection from an ENCODE search JSON.

Input: the JSON written by discover.sh (type=Annotation, annotation_type=
chromatin state, award.project=Roadmap, status=released, limit=all, with the
embedded file objects).  Every annotation must be a 'ChromHMM 18-state model'
with exactly one hg19 bed9 bigBed whose Roadmap alias is
``E###_18_core_K27ac_dense.bb``; anything else is fatal (no silent mixing of
the 15-state core model, ENCODE v4 ChromHMM, Segway, or other assemblies).

Selection: sort the annotations by ENCSR accession, then take COUNT at
evenly spaced ranks ``round(i * (N - 1) / (COUNT - 1))`` (first and last
included).
"""
from __future__ import annotations

import argparse
import json
import re
import sys


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("search_json")
    ap.add_argument("--count", type=int, default=40)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    with open(args.search_json) as fh:
        graph = json.load(fh)["@graph"]
    rows = []
    for ann in graph:
        acc = ann["accession"]
        desc = ann.get("description", "")
        if not desc.startswith("ChromHMM 18-state model for "):
            raise SystemExit(f"{acc}: unexpected description {desc!r}")
        if ann.get("annotation_type") != "chromatin state":
            raise SystemExit(f"{acc}: unexpected annotation_type")
        aliases = [a for a in ann.get("aliases", []) if a.startswith("roadmap-epigenomics:")]
        m = re.fullmatch(r"roadmap-epigenomics:(E\d{3})_chromhmm_18_state", aliases[0] if aliases else "")
        if not m:
            raise SystemExit(f"{acc}: unexpected aliases {ann.get('aliases')}")
        eid = m.group(1)
        files = ann.get("files", [])
        if len(files) != 1:
            raise SystemExit(f"{acc}: expected exactly one file, got {len(files)}")
        f = files[0]
        checks = {
            "file_format": "bigBed", "file_type": "bigBed bed9", "assembly": "hg19",
            "output_type": "semi-automated genome annotation", "annotation_type": "chromatin state",
        }
        for k, v in checks.items():
            if f.get(k) != v:
                raise SystemExit(f"{acc}/{f.get('accession')}: {k}={f.get(k)!r}, expected {v!r}")
        if f.get("aliases") != [f"roadmap-epigenomics:{eid}_18_core_K27ac_dense.bb"]:
            raise SystemExit(f"{acc}: unexpected file aliases {f.get('aliases')}")
        if not re.fullmatch(r"ENCFF[0-9A-Z]{6}", f["accession"]) or not re.fullmatch(r"[0-9a-f]{32}", f["md5sum"]):
            raise SystemExit(f"{acc}: bad file accession/md5")
        if f.get("href") != f"/files/{f['accession']}/@@download/{f['accession']}.bigBed":
            raise SystemExit(f"{acc}: unexpected href {f.get('href')}")
        label = desc[len("ChromHMM 18-state model for "):].replace("\t", " ")
        rows.append((acc, eid, f["accession"], int(f["file_size"]), f["md5sum"], label))
    rows.sort()
    n = len(rows)
    if n < args.count:
        raise SystemExit(f"only {n} annotations")
    if len({r[1] for r in rows}) != n:
        raise SystemExit("duplicate Roadmap epigenome ids")
    picks = sorted({round(i * (n - 1) / (args.count - 1)) for i in range(args.count)})
    if len(picks) != args.count:
        raise SystemExit("selection ranks collided")
    with open(args.out, "w") as fh:
        fh.write("annotation\tepigenome\tfile_accession\tfile_size\tmd5sum\tlabel\n")
        for i in picks:
            fh.write("\t".join(str(x) for x in rows[i]) + "\n")
    tot = sum(rows[i][3] for i in picks)
    print(f"annotations={n} selected={len(picks)} selected_bytes={tot} all_bytes={sum(r[3] for r in rows)}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
