#!/usr/bin/env python3
"""Summarize a sequential crawl of the RISE catalog-item listing.

Input: a directory of page JSON files fetched by discover.sh
(`/rise/api/catalog-item?itemsPerPage=100&page=N`). The listing ignores
query filters such as parameterId, so every page must be read.

Output (stdout, TSV): every catalog item whose attributes are
parameterName 'Lake/Reservoir Storage', parameterUnit 'af',
parameterTimestep 'daily', parameterTransformation 'instant', with its
source system, isModeled flag and the recipe decision. A per-source summary
of all daily 'af' items goes to stderr.

Only HAR (California-Great Basin / CVO) and lchdb2 (Lower Colorado hdb)
items are candidates: probes showed uchdb2, GPHYDROMET and CPNHydromet
storage items publish fractional acre-feet, and UCHDB2 items are modeled.
Within those two systems, the four small afterbay/forebay reservoirs whose
capacity never leaves the uint16 range are excluded (width honesty).
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

KEPT_SOURCES = {"HAR", "lchdb2"}
# Re-regulating afterbays / forebays (capacity < 25,000 af < 65,536 af).
AFTERBAYS = {10794: "Keswick", 10798: "Lewiston", 10819: "Natoma", 10837: "Spring Creek"}


def main() -> int:
    pages = sorted(Path(sys.argv[1]).glob("p*.json"), key=lambda p: int(p.stem[1:]))
    items: dict[int, dict] = {}
    total = None
    for page in pages:
        doc = json.loads(page.read_text(encoding="utf-8"))
        total = doc.get("meta", {}).get("totalItems", total)
        for entry in doc["data"]:
            attrs = entry["attributes"]
            items[int(attrs["_id"])] = attrs
    print(f"catalog_pages={len(pages)} items={len(items)} totalItems={total}", file=sys.stderr)
    if total is not None and len(items) != int(total):
        print(f"WARNING: crawled {len(items)} of {total} items", file=sys.stderr)

    summary = collections.Counter()
    for attrs in items.values():
        if attrs.get("parameterUnit") == "af" and attrs.get("parameterTimestep") == "daily":
            summary[(attrs["sourceCode"], attrs["parameterName"], attrs["parameterTransformation"],
                     bool(attrs["isModeled"]))] += 1
    for key, count in sorted(summary.items(), key=str):
        print("summary\t" + "\t".join(map(str, key)) + f"\t{count}", file=sys.stderr)

    cols = ["item_id", "source_code", "location_source_code", "is_modeled", "temporal_start",
            "location_name", "decision"]
    print("\t".join(cols))
    for item_id, attrs in sorted(items.items()):
        if not (attrs.get("parameterName") == "Lake/Reservoir Storage"
                and attrs.get("parameterUnit") == "af"
                and attrs.get("parameterTimestep") == "daily"
                and attrs.get("parameterTransformation") == "instant"):
            continue
        src = attrs["sourceCode"]
        if attrs["isModeled"]:
            decision = "excluded_modeled"
        elif src not in KEPT_SOURCES:
            decision = "excluded_source_fractional_af"
        elif item_id in AFTERBAYS:
            decision = "excluded_afterbay_u16_range"
        else:
            decision = "kept"
        title = attrs["itemTitle"]
        location = title.split(" Daily ")[0] if " Daily " in title else title.split(" daily ")[0]
        print("\t".join([str(item_id), src, str(attrs.get("locationSourceCode")),
                         str(bool(attrs["isModeled"])).lower(),
                         str(attrs.get("temporalStartDate", ""))[:10], location, decision]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
