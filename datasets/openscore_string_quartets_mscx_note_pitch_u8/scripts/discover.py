#!/usr/bin/env python3
"""Regenerate scores_pinned.tsv from the GitHub tree of the pinned commit.

Inputs (fetched by discover.sh with curl):
  tree.json   - https://api.github.com/repos/OpenScore/StringQuartets/git/trees/<commit>?recursive=1
  scores.tsv  - data/scores.tsv at the same commit
  rights_exclusions.tsv - committed in the recipe

The file list comes from the tree, not from scores.tsv: scores.tsv carries one
row (32239823, Mozart K.168) without a stored file, and several directories hold
more than one score file (Dvorak B.152 x12, Mozart K.464 x4, Mayer Op.14 x4).
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path


def main() -> int:
    tree_path, scores_path, excl_path, out_path = map(Path, sys.argv[1:5])
    tree = json.loads(tree_path.read_text(encoding="utf-8"))
    if tree.get("truncated"):
        raise SystemExit("tree listing is truncated")
    rows = {r["id"]: r for r in csv.DictReader(scores_path.open(encoding="utf-8"), delimiter="\t")}
    excluded = {r["score_id"] for r in csv.DictReader(excl_path.open(encoding="utf-8"), delimiter="\t")}
    out = []
    seen_ids = set()
    for entry in tree["tree"]:
        path = entry["path"]
        if entry["type"] != "blob" or not path.startswith("scores/"):
            continue
        m = re.search(r"/sq(\d+)\.(mscx|mscz)$", path)
        if not m:
            continue
        sid, ext = m.group(1), m.group(2)
        if sid in seen_ids:
            raise SystemExit(f"duplicate score id {sid}")
        seen_ids.add(sid)
        meta = rows.get(sid)
        if meta is None:
            raise SystemExit(f"score file {path} has no scores.tsv row")
        if sid in excluded:
            continue
        out.append((sid, ext, entry["size"], entry["sha"], meta["musescore_version"], meta["imslp"].strip(), path))
    missing_excl = excluded - seen_ids
    if missing_excl:
        raise SystemExit(f"exclusions not present in tree: {sorted(missing_excl)}")
    out.sort(key=lambda r: r[6])
    with out_path.open("w", encoding="utf-8", newline="") as fh:
        fh.write("score_id\tformat\tsize_bytes\tgit_blob_sha1\tmusescore_version\timslp_file\tpath\n")
        for r in out:
            fh.write("\t".join(str(x) for x in r) + "\n")
    print(f"tree_score_files={len(seen_ids)} excluded={len(excluded)} pinned={len(out)}"
          f" mscx={sum(1 for r in out if r[1] == 'mscx')} mscz={sum(1 for r in out if r[1] == 'mscz')}"
          f" bytes={sum(r[2] for r in out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
