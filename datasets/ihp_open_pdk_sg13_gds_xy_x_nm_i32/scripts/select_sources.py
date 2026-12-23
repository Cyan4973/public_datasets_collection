#!/usr/bin/env python3
"""Turn the pinned IHP-Open-PDK git tree JSON into sources.tsv.

Selection (all decided from tree metadata, before any payload download):

* only regular blobs (mode 100644); the 49 symlinks (mode 120000) are skipped
  because they point at other files in the tree
* only paths ending in ``.gds`` under ``ihp-sg13g2/``. The ``ihp-sg13cmos5l/``
  tree is a derived 5-metal variant of the same libraries: its stdcell library
  has the same X multiset as the G2 one (98.1 % overlap, probed), its LVS
  testcases are reduced-layer copies, and most of its DRC testcases are
  symlinks into the G2 tree. Keeping it would add near-duplicates.
* excluded: ``*golden*`` DRC reference copies, the whole KLayout DRC rule
  testcase tree ``libs.tech/klayout/tech/drc/testing/testcases/`` (hand-drawn
  rule-violation probes; several contain deliberate off-grid shapes, e.g. via1
  87 % and pin 94 % of X off the 5 nm grid, and most are below 1,000 X), and
  the per-cell LVS layouts ``lvs/testing/testcases/sg13g2_cells/`` (single
  standard cells that duplicate geometry already present in
  ``sg13g2_stdcell.gds``).
* plus the repository LICENSE and README.md (licence evidence; not samples).
"""
from __future__ import annotations

import json
import sys

COMMIT = "e73adb4045731ddec21634146d536380057f6a26"
RAW = f"https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/{COMMIT}/"


def keep(path: str) -> bool:
    if not path.startswith("ihp-sg13g2/") or not path.endswith(".gds"):
        return False
    if "golden" in path:
        return False
    if "/klayout/tech/drc/testing/testcases/" in path:
        return False
    if "/lvs/testing/testcases/sg13g2_cells/" in path:
        return False
    return True


def main() -> None:
    tree_path, out_path = sys.argv[1:3]
    with open(tree_path, encoding="utf-8") as fh:
        tree = json.load(fh)
    if tree.get("sha") != COMMIT:
        raise SystemExit(f"tree sha {tree.get('sha')} != pinned {COMMIT}")
    if tree.get("truncated"):
        raise SystemExit("tree listing is truncated")
    rows = []
    for e in tree["tree"]:
        if e["type"] != "blob":
            continue
        p = e["path"]
        if p in ("LICENSE", "README.md"):
            rows.append(("doc", p, e["size"], e["sha"]))
        elif e["mode"] == "100644" and keep(p):
            rows.append(("gds", p, e["size"], e["sha"]))
    rows.sort(key=lambda r: (r[0] != "doc", r[1]))
    shas = [r[3] for r in rows if r[0] == "gds"]
    if len(shas) != len(set(shas)):
        raise SystemExit("duplicate blob SHA in selection")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("kind\tpath\tsize_bytes\tgit_blob_sha1\turl\n")
        for kind, p, size, sha in rows:
            fh.write(f"{kind}\t{p}\t{size}\t{sha}\t{RAW}{p}\n")
    gds = [r for r in rows if r[0] == "gds"]
    print(f"selected gds={len(gds)} bytes={sum(r[2] for r in gds)} "
          f"docs={len(rows) - len(gds)} total_bytes={sum(r[2] for r in rows)}")


if __name__ == "__main__":
    main()
