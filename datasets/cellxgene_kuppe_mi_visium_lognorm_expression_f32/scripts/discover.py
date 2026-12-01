#!/usr/bin/env python3
"""Select the Kuppe et al. 2022 Visium sections from a CELLxGENE curation-API
collection JSON and print the pinned source table (TSV) on stdout.

Selection: assay label "Visium Spatial Gene Expression V1",
x_approximate_distribution == "NORMAL", schema 7.1.0, not tombstoned, exactly
one H5AD asset. The snRNA (10x 3' v3), snATAC and the one Visium section whose
x_approximate_distribution is null (RZ_P6 ACH0021) are therefore excluded.

ETags are appended by discover.sh from one-byte range GETs.
"""
from __future__ import annotations

import json
import re
import sys

COLLECTION_ID = "8191c283-0816-424b-9b61-c3e1d6258a77"
ASSAY = "Visium Spatial Gene Expression V1"


def slug(title: str) -> str:
    head = title.split("-Spatial multi-omic map")[0]
    m = re.fullmatch(r"(.+?) \((\w+)\)", head)
    if not m:
        raise SystemExit(f"unexpected title {title!r}")
    return f"{m.group(1)}_{m.group(2)}"


def zone(section: str) -> str:
    return section.split("_P")[0] if not section.startswith("control") else "control"


def main() -> int:
    coll = json.load(open(sys.argv[1], encoding="utf-8"))
    if coll.get("collection_id") != COLLECTION_ID:
        raise SystemExit("unexpected collection id")
    if coll.get("doi") != "10.1038/s41586-022-05060-x":
        raise SystemExit("unexpected collection DOI")
    rows = []
    for d in coll["datasets"]:
        labels = [a["label"] for a in d["assay"]]
        if labels != [ASSAY]:
            continue
        if d.get("x_approximate_distribution") != "NORMAL":
            print(f"# excluded {d['title']!r}: x_approximate_distribution={d.get('x_approximate_distribution')}",
                  file=sys.stderr)
            continue
        if d.get("tombstone") or d.get("schema_version") != "7.1.0":
            raise SystemExit(f"unexpected state for {d['title']!r}")
        h5 = [a for a in d["assets"] if a["filetype"] == "H5AD"]
        if len(h5) != 1:
            raise SystemExit(f"expected one H5AD asset for {d['title']!r}")
        url = h5[0]["url"]
        if url != f"https://datasets.cellxgene.cziscience.com/{d['dataset_version_id']}.h5ad":
            raise SystemExit(f"unexpected asset URL {url}")
        sec = slug(d["title"])
        rows.append((sec, zone(sec), d["dataset_id"], d["dataset_version_id"], url, str(h5[0]["filesize"]),
                     str(d["cell_count"]), ",".join(x["label"] for x in d["disease"]),
                     ",".join(d["donor_id"]), d["title"]))
    rows.sort()
    if len({r[0] for r in rows}) != len(rows):
        raise SystemExit("duplicate section slugs")
    print("\t".join(["section", "zone", "dataset_id", "dataset_version_id", "url", "filesize",
                     "cell_count", "disease", "donor_id", "title"]))
    for r in rows:
        print("\t".join(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
