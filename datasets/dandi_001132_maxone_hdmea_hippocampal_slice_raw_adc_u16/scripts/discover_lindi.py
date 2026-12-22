#!/usr/bin/env python3
"""Documentation only: resolve selection.tsv from the DANDI:001132 listing, the
LINDI JSON index of every asset (lindi.neurosift.org) and the asset records.

Usage: discover_lindi.py <discovery_dir>   (written by discover.sh)

Rule: keep every asset whose acquisition/ElectricalSeries/data has
conversion == 1.573562599332945e-06 V/code (the high-gain setting), dtype <u2,
chunks [78125, 64], filters [zlib level 4] and starting_time rate 20000.0;
the 42 assets at 6.29425039733178e-06 V/code (low gain) are excluded. For
every kept asset pin time-chunk row 0 x channel-chunks 0 and 1 (chunk keys
'0.0' and '0.1'). The LINDI offsets are only a starting point: download.sh
re-derives every chunk address from the file's own HDF5 chunk B-tree and
fails on any difference.
"""
import json
import sys
from pathlib import Path

HIGH_GAIN = 1.573562599332945e-06
LOW_GAIN = 6.29425039733178e-06
FIELDS = ["asset_id", "path", "blob_id", "size", "etag", "sha256", "frames", "channels", "chunk0", "chunk1"]


def load(value):
    return json.loads(value) if isinstance(value, str) else value


def main() -> int:
    root = Path(sys.argv[1])
    listing = json.loads((root / "assets_listing.json").read_text())["results"]
    rows, low = [], 0
    for item in sorted(listing, key=lambda a: a["path"]):
        refs = json.loads((root / "lindi" / f"{item['asset_id']}.json").read_text())["refs"]
        base = "acquisition/ElectricalSeries/data/"
        zarray = load(refs[base + ".zarray"])
        zattrs = load(refs[base + ".zattrs"])
        rate = load(refs["acquisition/ElectricalSeries/starting_time/.zattrs"]).get("rate")
        if zattrs.get("conversion") == LOW_GAIN:
            low += 1
            continue
        if zattrs.get("conversion") != HIGH_GAIN:
            raise SystemExit(f"unexpected conversion {zattrs.get('conversion')} in {item['path']}")
        if (zarray["dtype"], zarray["chunks"], zarray["filters"], zarray["compressor"], rate) != (
                "<u2", [78125, 64], [{"id": "zlib", "level": 4}], None, 20000.0):
            raise SystemExit(f"unexpected layout in {item['path']}: {zarray} rate={rate}")
        frames, channels = zarray["shape"]
        c0, c1 = refs[base + "0.0"], refs[base + "0.1"]
        record = json.loads((root / "assets" / f"{item['asset_id']}.json").read_text())
        rows.append([item["asset_id"], item["path"], item["blob"], item["size"],
                     record["digest"]["dandi:dandi-etag"], record["digest"]["dandi:sha2-256"],
                     frames, channels, f"{c0[1]}:{c0[2]}", f"{c1[1]}:{c1[2]}"])
    print("\t".join(FIELDS))
    for row in rows:
        print("\t".join(str(v) for v in row))
    print(f"high_gain={len(rows)} low_gain={low} total={len(listing)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
