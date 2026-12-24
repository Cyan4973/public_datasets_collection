#!/usr/bin/env python3
"""Metadata-only discovery that produced sources.tsv (not run by download.sh).

1. List s3://umbra-open-data-catalog/sar-data/tasks/Hetch Hetchy Reservoir/
   anonymously with curl (ListObjectsV2, list-type=2, continuation tokens).
2. Keep every *_GEC.tif whose collect core name starts with 2023- (the
   Umbra-04/05/06 2023 generation; later years switch to LZW-compressed,
   16001x16001 processor-4.x GECs and are excluded).
3. Range-GET the first 65,536 bytes of each, parse IFD0 with gec_tiff and keep
   only files passing gec_tiff.assert_regime (Compression 1, 8-bit, 1 sample,
   512x512 tiles, ...). On 2026-12-24 all 47 2023 GECs conformed.
4. Keep the conforming files with object size <= 90,000,000 bytes (14 files,
   62.7-89.4 MB, each a whole-scene uncompressed tiled raster), sorted by
   object size then collect name. The next size class is 107,224,894 bytes.
5. Infer the multipart part size from the S3 ETag part count (8 MiB here).

Usage: python3 -I discover.py --work /tmp/dir --out sources.tsv
"""
from __future__ import annotations

import argparse
import html
import io
import os
import re
import subprocess
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gec_tiff  # noqa: E402

BUCKET = "https://umbra-open-data-catalog.s3.amazonaws.com/"
PREFIX = "sar-data/tasks/Hetch Hetchy Reservoir/"
MAX_OBJECT_BYTES = 90_000_000
MIB = 1 << 20
COLUMNS = ["ordinal", "core", "size", "etag", "part_size", "last_modified", "width", "height",
           "tiles", "collector", "url", "key"]


def curl(args):
    cmd = ["curl", "-fsS", "--max-time", "120", "--retry", "3"] + args
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def list_prefix():
    rows, tok = [], ""
    while True:
        url = f"{BUCKET}?list-type=2&max-keys=1000&prefix={urllib.parse.quote(PREFIX)}"
        if tok:
            url += "&continuation-token=" + urllib.parse.quote(tok, safe="")
        txt = curl([url]).decode("utf-8")
        for c in re.findall(r"<Contents>(.*?)</Contents>", txt, re.S):
            key = html.unescape(re.search(r"<Key>(.*?)</Key>", c).group(1))
            size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
            etag = html.unescape(re.search(r"<ETag>(.*?)</ETag>", c).group(1)).strip('"')
            lm = re.search(r"<LastModified>(.*?)</LastModified>", c).group(1)
            rows.append((key, size, etag, lm))
        m = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", txt)
        if not m:
            return rows
        tok = html.unescape(m.group(1))


def part_size_for(size, etag):
    n = int(etag.split("-")[1])
    for p in (8 * MIB, 16 * MIB, 5 * MIB):
        if -(-size // p) == n:
            return p
    raise SystemExit(f"cannot infer part size for {size} {etag}")


class _Head(io.BytesIO):
    """BytesIO over a header prefix; reads past it fail loudly."""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    rows = list_prefix()
    gec = [r for r in rows if r[0].endswith("_GEC.tif") and r[0].rsplit("/", 1)[-1].startswith("2023-")]
    print(f"listed {len(rows)} keys, {len(gec)} 2023 GEC.tif", file=sys.stderr)
    keep = []
    for key, size, etag, lm in gec:
        core = key.rsplit("/", 1)[-1][: -len("_GEC.tif")]
        url = BUCKET + urllib.parse.quote(key)
        head = curl(["-r", "0-65535", url])
        try:
            tags = gec_tiff.read_ifd0(_Head(head))
            w, h, offs, _ = gec_tiff.assert_regime(tags, size)
        except gec_tiff.GecError as e:
            print(f"exclude {core}: {e}", file=sys.stderr)
            continue
        if size > MAX_OBJECT_BYTES:
            continue
        keep.append((size, core, etag, lm, w, h, len(offs), key, url))
    keep.sort()
    with open(a.out, "w", encoding="utf-8") as o:
        o.write("\t".join(COLUMNS) + "\n")
        for i, (size, core, etag, lm, w, h, nt, key, url) in enumerate(keep, 1):
            collector = "Umbra-" + core.rsplit("UMBRA-", 1)[1]
            o.write("\t".join(map(str, [i, core, size, etag, part_size_for(size, etag), lm, w, h, nt,
                                        collector, url, key])) + "\n")
    print(f"selected {len(keep)}", file=sys.stderr)


if __name__ == "__main__":
    main()
