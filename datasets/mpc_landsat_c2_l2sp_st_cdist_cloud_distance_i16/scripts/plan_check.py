#!/usr/bin/env python3
"""Semantic check of the pinned plan (sources.tsv); shared by download/build/verify.

Usage: plan_check.py <plan.tsv> <expected_scenes> <expected_download_bytes>

Every row must be a Landsat 8/9 OLI-TIRS Collection 2 L2SP Tier 1 product of
its WRS-2 path/row, dated 2023-2025, with 3 <= cloud <= 30, the canonical
landsateuwest ST_CDIST href, a plausible size, an Azure Content-MD5, one scene
per path/row, and a predicted primary output (2 * rows * cols summed) <= 1e9.
"""
from __future__ import annotations

import csv
import re
import sys

HEADER = ["region_id", "region_label", "wrs_path", "wrs_row", "cloud_target", "item_id", "product_id", "platform",
          "datetime", "cloud_cover", "cloud_cover_land", "sun_elevation", "proj_rows", "proj_cols", "candidates",
          "url", "size_bytes", "content_md5_b64", "ovr_fill", "ovr_zero", "ovr_gt255", "ovr_max"]
PREFIX = {"landsat-8": "LC08", "landsat-9": "LC09"}


def load(path: str) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter="\t")
        got = next(reader)
        if got != HEADER:
            raise SystemExit(f"FATAL: plan header {got} != {HEADER}")
        return [dict(zip(HEADER, r)) for r in reader if r]


def check(rows: list[dict], want_scenes: int, want_bytes: int) -> tuple[int, int]:
    for r in rows:
        if any(v == "" for v in r.values()):
            raise SystemExit(f"FATAL: empty plan field in {r['item_id']}")
        p, w = r["product_id"], f"{r['wrs_path']}{r['wrs_row']}"
        pre = PREFIX.get(r["platform"])
        if pre is None or not re.fullmatch(rf"{pre}_L2SP_{w}_(\d{{8}})_\d{{8}}_02_T1", p) \
                or r["item_id"] != p[:25] + "_02_T1":
            raise SystemExit(f"FATAL: product {p} / item {r['item_id']} is not a Landsat 8/9 L2SP T1 C2 product of {w}")
        want_url = (f"https://landsateuwest.blob.core.windows.net/landsat-c2/level-2/standard/oli-tirs/"
                    f"{p[17:21]}/{r['wrs_path']}/{r['wrs_row']}/{p}/{p}_ST_CDIST.TIF")
        if r["url"] != want_url:
            raise SystemExit(f"FATAL: unexpected URL {r['url']}")
        day = r["datetime"][:10]
        if not ("2023-01-01" <= day <= "2025-12-31") or day.replace("-", "") != p[17:25]:
            raise SystemExit(f"FATAL: {p} datetime {r['datetime']} outside 2023-2025 or not the product date")
        if not 3.0 <= float(r["cloud_cover"]) <= 30.0:
            raise SystemExit(f"FATAL: {p} cloud cover {r['cloud_cover']} outside 3..30")
        if not 2_000_000 <= int(r["size_bytes"]) <= 60_000_000:
            raise SystemExit(f"FATAL: {p} implausible size {r['size_bytes']}")
        if not re.fullmatch(r"[A-Za-z0-9+/]{22}==", r["content_md5_b64"]):
            raise SystemExit(f"FATAL: {p} malformed Content-MD5 {r['content_md5_b64']}")
        if not (6000 <= int(r["proj_rows"]) <= 9500 and 6000 <= int(r["proj_cols"]) <= 9500):
            raise SystemExit(f"FATAL: {p} implausible shape {r['proj_rows']}x{r['proj_cols']}")
    if len({r["url"] for r in rows}) != len(rows) or len({(r["wrs_path"], r["wrs_row"]) for r in rows}) != len(rows) \
            or len({r["region_id"] for r in rows}) != len(rows):
        raise SystemExit("FATAL: duplicate URL, region, or more than one scene per path/row")
    total = sum(int(r["size_bytes"]) for r in rows)
    primary = sum(2 * int(r["proj_rows"]) * int(r["proj_cols"]) for r in rows)
    if (len(rows), total) != (want_scenes, want_bytes):
        raise SystemExit(f"FATAL: plan has {len(rows)} scenes/{total} bytes, pinned {want_scenes}/{want_bytes}")
    if primary > 1_000_000_000:
        raise SystemExit(f"FATAL: predicted primary output {primary} > 1e9")
    return total, primary


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    rows = load(argv[1])
    total, primary = check(rows, int(argv[2]), int(argv[3]))
    print(f"plan_ok scenes={len(rows)} download_bytes={total} predicted_primary_bytes={primary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
