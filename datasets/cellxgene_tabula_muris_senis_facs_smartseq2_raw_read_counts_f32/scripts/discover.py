#!/usr/bin/env python3
"""Select the Tabula Muris Senis FACS Smart-seq2 per-tissue datasets from the
CELLxGENE curation-API collection JSON and print the pinned source table (TSV)
on stdout. Documentation of how sources.tsv was resolved; not on the download
path.

Selection, in order:
1. assay labels exactly ["Smart-seq2"] (NOT the title: the collection carries
   10x 3' v2 per-tissue datasets under near-identical titles, and the two
   Large-intestine datasets have their "- Smart-seq2"/"- 10x" title suffixes
   swapped relative to their assay metadata; assay, feature_count 21025 and
   cell counts agree that the 8,311-cell one is the Smart-seq2 dataset);
2. drop the "All - ..." union datasets (they duplicate the per-tissue cells);
3. schema 7.1.0, not tombstoned, exactly one H5AD asset, one tissue,
   feature_count 21025, raw_data_location "raw.X";
4. size cap: the estimated primary size (4 bytes x cell_count x
   mean_genes_per_cell) of all 23 tissues is ~1.11 GB, above the repository's
   1 GB cap, so the tissues with the largest estimate are dropped one at a
   time until the estimate is <= 900 MB (this drops Bone marrow and Large
   intestine). Dropped tissues are reported on stderr.

ETags are appended by discover.sh from one-byte range GETs.
"""
from __future__ import annotations

import json
import re
import sys

COLLECTION_ID = "0b9d8a04-bb9d-44da-aa27-705bb65b54eb"
DOI = "10.1038/s41586-020-2496-1"
FEATURES = 21025
EST_CAP_BYTES = 900_000_000


def slug(title: str) -> str:
    head = re.split(r" [—-] A single-cell transcriptomic atlas", title)[0]
    return re.sub(r"[^a-z0-9]+", "_", head.lower()).strip("_")


def main() -> int:
    coll = json.load(open(sys.argv[1], encoding="utf-8"))
    if coll.get("collection_id") != COLLECTION_ID or coll.get("doi") != DOI:
        raise SystemExit("unexpected collection id or DOI")
    rows = []
    for d in coll["datasets"]:
        labels = [a["label"] for a in d["assay"]]
        if labels != ["Smart-seq2"]:
            continue
        if d["title"].startswith("All "):
            print(f"# excluded union dataset {d['title']!r}", file=sys.stderr)
            continue
        if d.get("tombstone") or d.get("schema_version") != "7.1.0":
            raise SystemExit(f"unexpected state for {d['title']!r}")
        if d.get("feature_count") != FEATURES or d.get("raw_data_location") != "raw.X" or len(d["tissue"]) != 1:
            raise SystemExit(f"unexpected features/raw location/tissue for {d['title']!r}")
        h5 = [a for a in d["assets"] if a["filetype"] == "H5AD"]
        if len(h5) != 1:
            raise SystemExit(f"expected one H5AD asset for {d['title']!r}")
        url = h5[0]["url"]
        if url != f"https://datasets.cellxgene.cziscience.com/{d['dataset_version_id']}.h5ad":
            raise SystemExit(f"unexpected asset URL {url}")
        est = 4 * d["cell_count"] * d["mean_genes_per_cell"]
        rows.append({"tissue": slug(d["title"]), "dataset_id": d["dataset_id"],
                     "dataset_version_id": d["dataset_version_id"], "url": url,
                     "filesize": str(h5[0]["filesize"]), "cell_count": str(d["cell_count"]),
                     "mean_genes_per_cell": f"{d['mean_genes_per_cell']:.3f}", "est": est,
                     "tissue_label": d["tissue"][0]["label"], "title": d["title"]})
    if len(rows) != 23 or len({r["tissue"] for r in rows}) != 23:
        raise SystemExit(f"expected 23 distinct Smart-seq2 tissue datasets, found {len(rows)}")
    total = sum(r["est"] for r in rows)
    print(f"# all 23 tissues: estimated primary bytes {total:.0f}", file=sys.stderr)
    while total > EST_CAP_BYTES:
        big = max(rows, key=lambda r: r["est"])
        rows.remove(big)
        total -= big["est"]
        print(f"# dropped (size cap) {big['tissue']}: estimated {big['est']:.0f} bytes; remaining {total:.0f}",
              file=sys.stderr)
    rows.sort(key=lambda r: r["tissue"])
    cols = ["tissue", "dataset_id", "dataset_version_id", "url", "filesize", "cell_count",
            "mean_genes_per_cell", "tissue_label", "title"]
    print("\t".join(cols))
    for r in rows:
        print("\t".join(r[c] for c in cols))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
