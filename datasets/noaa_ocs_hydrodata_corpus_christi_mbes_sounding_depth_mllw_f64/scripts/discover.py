"""Select the pinned survey list (surveys.tsv) from a dated bucket listing + STAC items.

Inputs (produced by discover.sh with curl; this script does no network I/O):
  --listing  TSV of `03-Staging/Qualified/` ListObjectsV2 rows: key, last_modified, etag, size
  --stac-dir directory holding the `Qualified/<id>/<id>.json` STAC items (flat, <id>.json)
  --out      surveys.tsv to write

Selection rule:
  * STAC Feature with properties "Source Institution" == "Port of Corpus Christi"
    and "Data License Type" == "CC-BY-4.0" (all other institutions and licenses dropped)
  * the item has the asset <id>_MB_MLLW_1of1.parquet (multibeam, MLLW, single part);
    singlebeam VB-only items are dropped
  * the asset href key is present in the listing; its ETag, size and the STAC
    asset SHA256 are pinned
  * UTMs == "UTM 14"
  * re-issued surveys (same survey name and same survey dates, overlapping
    footprint under a new E-number) keep only the later re-issue: see SUPERSEDED
  * surveys listed in excluded_surveys.tsv (next to surveys.tsv) are dropped: Z off the
    0.001 m lattice (feet-derived), stored row order a random spatial permutation
    (local_step_fraction < 0.5), or Z on the 0.1 ft lattice rounded to mm
    (ft_lattice_share >= 0.5, repair 2). All are measured on the decoded files by
    scripts/hydro_z.py, which enforces them again in check-file/build/verify.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

INSTITUTION = "Port of Corpus Christi"
LICENSE = "CC-BY-4.0"
BASE = "https://noaa-ocs-hydrodata-pds.s3.amazonaws.com/"
# survey dropped -> survey kept (same survey re-issued under a newer contract/project)
SUPERSEDED = {
    # Oil Dock 8, 2025-02-17: E00288 (ESD-HSD-25, 28,149 soundings, 2 m grid) was re-issued as
    # E01622 (ESD-K906-POCC-26, 31,182 soundings, 4 m grid + Descriptive Report); bboxes overlap 98%.
    "E00288": "E01622",
}
COLUMNS = ["survey_id", "start", "end", "survey_name", "project_id", "license", "parquet_key",
           "size", "etag_md5", "sha256"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--listing", required=True)
    ap.add_argument("--stac-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--listing-date", required=True)
    a = ap.parse_args()
    listing = {}
    with open(a.listing, encoding="utf-8") as fh:
        for line in fh:
            key, lm, etag, size = line.rstrip("\n").split("\t")
            listing[key] = (lm, etag, int(size))
    rows = []
    for name in sorted(os.listdir(a.stac_dir)):
        if not name.endswith(".json"):
            continue
        d = json.load(open(os.path.join(a.stac_dir, name), encoding="utf-8"))
        if d.get("type") != "Feature":
            continue
        p = d["properties"]
        if p.get("Source Institution") != INSTITUTION or p.get("Data License Type") != LICENSE:
            continue
        sid = d["id"]
        asset = d["assets"].get(f"{sid}_MB_MLLW_1of1.parquet")
        if not asset:
            continue
        if p.get("UTMs") != "UTM 14":
            raise SystemExit(f"{sid}: unexpected UTMs {p.get('UTMs')!r}")
        href = asset["href"]
        if not href.startswith(BASE):
            raise SystemExit(f"{sid}: unexpected href {href}")
        key = href[len(BASE):]
        if key not in listing:
            raise SystemExit(f"{sid}: {key} not in listing")
        lm, etag, size = listing[key]
        rows.append([sid, p["start"], p["end"], p["Survey Name"], p["Project ID"], p["Data License Type"],
                     key, str(size), etag, asset["SHA256"]])
    ids = {r[0] for r in rows}
    for old, new in SUPERSEDED.items():
        if old not in ids or new not in ids:
            raise SystemExit(f"superseded pair {old}->{new} not both present")
    rows = [r for r in rows if r[0] not in SUPERSEDED]
    excl_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "excluded_surveys.tsv")
    excluded = set()
    with open(excl_path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip() and not line.startswith("#"):
                excluded.add(line.split("\t", 1)[0])
    rows = [r for r in rows if r[0] not in excluded]
    rows.sort()
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(f"# Port of Corpus Christi MB_MLLW_1of1 sounding parquets, s3://noaa-ocs-hydrodata-pds "
                 f"03-Staging/Qualified/, listing {a.listing_date}; written by scripts/discover.py\n")
        fh.write("#" + "\t".join(COLUMNS) + "\n")
        for r in rows:
            if any("\t" in x for x in r):
                raise SystemExit(f"tab in field of {r[0]}")
            fh.write("\t".join(r) + "\n")
    print(f"surveys={len(rows)} bytes={sum(int(r[7]) for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
