#!/usr/bin/env python3
"""Phrase checks for the captured rights / provenance documents.

    rights_check.py <kind> <file>

kinds:
  aws   USGS-managed AWS Open Data Registry entry "USGS Landsat" (YAML or page):
        the USGS license statement and the USGS as manager.
  usgs  USGS data policy page (Public Imagery section): Landsat named as
        public domain imagery, redistributable without restriction.
  gcp   Google Cloud public-datasets Landsat page: the gcp-public-data-landsat
        bucket is the USGS/NASA Landsat Collection 1 dataset (provenance only,
        not a grant).
"""
from __future__ import annotations

import html
import re
import sys

PHRASES = {
    "aws": ["There are no restrictions on Landsat data downloaded from the USGS",
            "it can be used or redistributed as desired",
            "United States Geological Survey"],
    "usgs": ["public domain (such as Landsat or ASTER)",
             "may be used, shared, transferred, or redistributed without restriction"],
    "gcp": ["Landsat Collection 1 data",
            "United States Geological Survey (USGS) and NASA"],
}


def normalize(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", text)


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in PHRASES:
        print(__doc__, file=sys.stderr)
        return 2
    with open(argv[2], "rb") as fh:
        text = normalize(fh.read())
    missing = [p for p in PHRASES[argv[1]] if p not in text]
    if missing:
        print(f"rights_check {argv[1]} FAIL {argv[2]}: missing {missing}", file=sys.stderr)
        return 1
    print(f"rights_check {argv[1]} ok {argv[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
