#!/usr/bin/env python3
"""Resolve the pinned ODF selection (sources.tsv) from the IIS directory
listing of mrors_0xxx/odf/ and the volume MD5 manifest mrors_0xxx_261202.md5.

Usage: discover.py <odf_listing.html> <mrors_0xxx_261202.md5> > sources.tsv

Selection rule (deterministic):
  * every <stem>.odf in the listing that has a matching <stem>.lbl;
  * drop ODFs smaller than MIN_ODF_BYTES (fewer than 10,000 36-byte records:
    16 of 3,554 files on 2026-12-21, down to 8 KB);
  * sort the remaining stems ascending (= chronological, the names encode
    YYYY_DDD_HHMM) and keep every STEP-th one starting with the first.
Each kept stem gets the listing sizes of its .odf and .lbl and both MD5s from
the volume manifest (fatal if any is missing).
"""
import re
import sys

MIN_ODF_BYTES = 360_000
STEP = 6


def main() -> int:
    listing, md5_path = sys.argv[1], sys.argv[2]
    html = open(listing, encoding="latin-1").read()
    rows = re.findall(r'(\d+) <A HREF="[^"]*/odf/([^"/]+)">', html, re.I)
    size = {name.lower(): int(sz) for sz, name in rows}
    md5 = {}
    for line in open(md5_path, encoding="latin-1"):
        m = re.match(r"([0-9A-Fa-f]{32})\s+mrors_0xxx\\odf\\(\S+)\s*$", line)
        if m:
            md5[m.group(2).lower()] = m.group(1).lower()
    stems = sorted(n[:-4] for n in size if n.endswith(".odf") and n[:-4] + ".lbl" in size)
    if len(stems) < 3000:
        raise SystemExit(f"only {len(stems)} ODF stems in listing")
    eligible = [s for s in stems if size[s + ".odf"] >= MIN_ODF_BYTES]
    chosen = eligible[::STEP]
    print("stem\todf_bytes\todf_md5\tlbl_bytes\tlbl_md5")
    for s in chosen:
        if size[s + ".odf"] % 36:
            raise SystemExit(f"{s}.odf size not a multiple of 36")
        for ext in (".odf", ".lbl"):
            if s + ext not in md5:
                raise SystemExit(f"{s}{ext} missing from MD5 manifest")
        print(f"{s}\t{size[s + '.odf']}\t{md5[s + '.odf']}\t{size[s + '.lbl']}\t{md5[s + '.lbl']}")
    print(f"listing_stems={len(stems)} eligible={len(eligible)} chosen={len(chosen)} "
          f"odf_bytes={sum(size[s + '.odf'] for s in chosen)} "
          f"lbl_bytes={sum(size[s + '.lbl'] for s in chosen)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
