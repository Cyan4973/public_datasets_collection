#!/usr/bin/env python3
"""Select the CA21_Bunds LAZ tiles from a ListObjectsV2 listing (content-blind).

Reads the S3/MinIO ListObjectsV2 XML of prefix CA21_Bunds/ in the anonymous
OpenTopography bucket pc-bulk, keeps the .laz keys whose size lies in
[1,000,000, 50,000,000] bytes (whole tiles small enough to decode with the
pure-Python LASzip decoder; this band is mostly partial/edge tiles of the
survey strip) and prints key, size and LastModified as TSV, sorted by key.
The MinIO ETags of this bucket are all '00000000000000000000000000000000-1'
placeholders, so no ETag is pinned.
Usage: select_tiles.py LISTING.xml > selected.tsv
"""
import re
import sys

MIN_SIZE = 1_000_000
MAX_SIZE = 50_000_000
PREFIX = "CA21_Bunds/"


def main():
    xml = open(sys.argv[1], encoding="utf-8").read()
    if "<IsTruncated>false</IsTruncated>" not in xml:
        raise SystemExit("listing is truncated; paginate before selecting")
    items = re.findall(r"<Key>([^<]*)</Key><LastModified>([^<]*)</LastModified>"
                       r"<ETag>[^<]*</ETag><Size>(\d+)</Size>", xml)
    laz = [(k, int(s), lm) for k, lm, s in items if k.startswith(PREFIX) and k.endswith(".laz")]
    sel = sorted(t for t in laz if MIN_SIZE <= t[1] <= MAX_SIZE)
    print(f"# keys={len(items)} laz={len(laz)} laz_bytes={sum(t[1] for t in laz)} "
          f"selected={len(sel)} selected_bytes={sum(t[1] for t in sel)}", file=sys.stderr)
    for k, s, lm in sel:
        print(f"{k[len(PREFIX):]}\t{s}\t{lm}")


if __name__ == "__main__":
    main()
