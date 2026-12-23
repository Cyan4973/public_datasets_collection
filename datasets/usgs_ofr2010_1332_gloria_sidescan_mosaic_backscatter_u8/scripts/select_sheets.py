#!/usr/bin/env python3
"""Documentation helper: turn the discover.sh inventory into sheets.tsv.

Rule (fixed, deterministic):
  1. keep top-level 50 m quadrangle zips named <prefix>_qNN.zip only
     (drops the a/b split sheets such as bs_q14b.zip and hw2_q30a.zip;
     the 250 m composite mosaics live in composite/ and are never listed);
  2. keep zips of at least 8,000,000 bytes (coverage pre-screen: a zip of a
     fully covered ~18 MB sheet is ~11-14 MB, while the 5.3 MB cym_q02 is 60 %
     background; the final fill rule, <= 30 % pixels equal to 255, is applied
     by build.sh);
  3. within each region, sort by zip name and take every 6th entry starting
     at the first, so that all 13 regions contribute; output sorted by
     (region, sheet).
Usage: python3 -I select_sheets.py inventory.tsv sheets.tsv
"""
import csv
import re
import sys

MIN_ZIP_BYTES = 8_000_000
STRIDE = 6
BASE = "https://pubs.usgs.gov/of/2010/1332/gloria_data"


def main() -> int:
    src, dst = sys.argv[1], sys.argv[2]
    with open(src, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    quads = [r for r in rows if re.fullmatch(r"[a-z0-9]+_q\d\d\.zip", r["zip"])]
    big = sorted((r for r in quads if int(r["size_bytes"]) >= MIN_ZIP_BYTES), key=lambda r: (r["region"], r["zip"]))
    chosen = []
    for region in sorted({r["region"] for r in big}):
        chosen += [r for r in big if r["region"] == region][::STRIDE]
    with open(dst, "w", newline="", encoding="utf-8") as fh:
        fh.write("region\tsheet\tsize_bytes\tlast_modified\tetag\turl\n")
        for r in chosen:
            sheet = r["zip"][:-4]
            fh.write(f"{r['region']}\t{sheet}\t{r['size_bytes']}\t{r['last_modified']}\t{r['etag']}\t{BASE}/{r['region']}/{r['zip']}\n")
    print(f"inventory={len(rows)} quadrangle_50m={len(quads)} >=8MB={len(big)} selected={len(chosen)} "
          f"bytes={sum(int(r['size_bytes']) for r in chosen)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
