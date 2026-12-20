#!/usr/bin/env python3
"""Resolve the pinned MagIC contribution list (sources.tsv) from metadata.

Inputs (fetched by discover.sh with curl):
  * the MagIC contribution search snapshot
    (GET https://api.earthref.org/v1/MagIC/search/contribution?n_max_rows=10000)
  * all DataCite DOI pages for 10.7288/V4/MAGIC/* (cursor paging,
    fields doi,rightsList)

Rules:
  * group contributions by reference DOI (MagIC re-uploads of the same paper
    get new contribution ids and duplicate the measurement table); keep the
    contribution with the newest timestamp per reference; contributions without
    a reference form their own group;
  * keep only contributions whose own DataCite DOI 10.7288/V4/MAGIC/<id>
    declares rightsIdentifier cc-by-4.0 (legacy DOIs with an empty rightsList
    and contributions without a DOI are dropped).
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import sys


def load_rights(pages: list[str]) -> dict[int, tuple[str, ...]]:
    rights: dict[int, tuple[str, ...]] = {}
    total = None
    for path in pages:
        doc = json.load(open(path, encoding="utf-8"))
        total = doc.get("meta", {}).get("total", total)
        for item in doc.get("data", []):
            attrs = item["attributes"]
            doi = attrs["doi"].lower()
            if not doi.startswith("10.7288/v4/magic/"):
                continue
            cid = int(doi.rsplit("/", 1)[1])
            rights[cid] = tuple(sorted(str(r.get("rightsIdentifier", "")).lower() for r in attrs.get("rightsList") or []))
    if total is not None and len(rights) != int(total):
        raise SystemExit(f"DataCite pages incomplete: {len(rights)} DOIs != meta.total {total}")
    return rights


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--search", required=True)
    ap.add_argument("--datacite-glob", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    search = json.load(open(args.search, encoding="utf-8"))
    results = search["results"]
    if len(results) != int(search["total"]):
        raise SystemExit(f"search snapshot incomplete: {len(results)} != total {search['total']}")
    rights = load_rights(sorted(glob.glob(args.datacite_glob)))

    groups: dict[object, list[dict]] = collections.defaultdict(list)
    for row in results:
        key = row.get("reference") or ("noref", row["id"])
        groups[key].append(row)
    latest = [max(rows, key=lambda r: (r["timestamp"], r["id"])) for rows in groups.values()]
    kept = [r for r in latest if rights.get(r["id"]) == ("cc-by-4.0",)]
    kept.sort(key=lambda r: r["id"])
    stats = collections.Counter(
        "cc-by-4.0" if rights.get(r["id"]) == ("cc-by-4.0",) else ("no_doi" if r["id"] not in rights else "no_rights")
        for r in latest
    )
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("contribution_id\tversion\ttimestamp\treference\tdoi\tdatacite_rights\n")
        for r in kept:
            ref = (r.get("reference") or "").replace("\t", " ")
            fh.write(f"{r['id']}\t{r.get('version', '') if r.get('version') is not None else ''}\t{r['timestamp']}\t{ref}\t10.7288/V4/MAGIC/{r['id']}\tcc-by-4.0\n")
    print(f"contributions={len(results)} reference_groups={len(groups)} latest_per_group={len(latest)} "
          f"outcomes={dict(stats)} pinned={len(kept)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
