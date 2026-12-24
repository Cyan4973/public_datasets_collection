#!/usr/bin/env python3
"""Deterministic selection of the FSL FEAT subject-level Z maps of NeuroVault
collection 1435 from the one-page API image listing.

Usage: select_maps.py <images_listing.json> <out_selection.tsv>

Kept: every image whose file lives in a per-subject FSL NIDM-Results pack
(media/images/1435/fsl_dsNNN_sub-NN.nidm/) and whose basename is
ZStatistic.nii.gz / ZStatistic_T00k.nii.gz, with map_type 'Z map'.
Excluded: group packs (fsl_dsNNN_group.nidm, MNI 91x109x91), every
TStatistic file (FSL T siblings of the same contrasts, SPM T maps with NaN
background), and anything else in the collection. Rows sorted by API id;
http:// file URLs are rewritten to https://.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

COLLECTION_ID = 1435
FILE_RE = re.compile(
    r"^https?://neurovault\.org/media/images/1435/fsl_(ds\d{3})_(sub-\d{2})\.nidm/"
    r"(ZStatistic(?:_T00[1-9])?)\.nii\.gz$"
)
NAME_PREFIX = "Z-Statistic Map: "
HEADER = ["api_id", "study", "subject", "stat_file", "contrast", "file_size", "url"]


def main() -> None:
    listing = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    if listing.get("next") is not None:
        raise SystemExit("listing is paged; expected a single page (limit=1000)")
    rows = []
    for rec in listing["results"]:
        if rec.get("collection_id") != COLLECTION_ID:
            raise SystemExit(f"foreign image {rec.get('id')}")
        m = FILE_RE.match(rec.get("file", ""))
        if not m:
            continue
        if rec.get("map_type") != "Z map":
            raise SystemExit(f"{rec['id']}: ZStatistic file with map_type {rec.get('map_type')!r}")
        name = rec.get("name", "")
        if not name.startswith(NAME_PREFIX):
            raise SystemExit(f"{rec['id']}: unexpected name {name!r}")
        contrast = name[len(NAME_PREFIX):].strip()
        if "\t" in contrast or not contrast:
            raise SystemExit(f"{rec['id']}: bad contrast label {contrast!r}")
        url = "https://" + rec["file"].split("://", 1)[1]
        rows.append([int(rec["id"]), m.group(1), m.group(2), m.group(3), contrast,
                     int(rec["file_size"]), url])
    rows.sort(key=lambda r: r[0])
    keys = [(r[1], r[2], r[3]) for r in rows]
    if len(keys) != len(set(keys)):
        raise SystemExit("duplicate (study, subject, stat_file) entries")
    with open(sys.argv[2], "w", encoding="utf-8") as fh:
        fh.write("\t".join(HEADER) + "\n")
        for r in rows:
            fh.write("\t".join(str(v) for v in r) + "\n")
    print(f"selected {len(rows)} maps, {sum(r[5] for r in rows)} gz bytes")


if __name__ == "__main__":
    main()
