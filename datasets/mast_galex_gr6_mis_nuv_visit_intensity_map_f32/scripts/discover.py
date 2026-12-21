#!/usr/bin/env python3
"""Helpers for discover.sh (all network I/O stays in curl).

  discover.py header <gz_prefix> <key> <etag> <size> <last_modified> <tile>
      -> prints one sources.tsv row, or exits 3 with a reason on stderr.
  discover.py sep <sources_partial.tsv> <ra> <dec>
      -> exits 3 if (ra, dec) is within 1.5 deg of an already accepted pick.
"""
import hashlib
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import galex_fits as gf  # noqa: E402

BASE = "https://stpubdata.s3.amazonaws.com/"


def cmd_header(argv):
    path, key, etag, size, last_mod, tile = argv
    try:
        h, hb, raw = gf.header_from_gz_prefix(path)
        exptime = gf.check_regime(h, tile)
    except (ValueError, KeyError, UnicodeDecodeError) as exc:
        print(f"reject key={key} reason={exc}", file=sys.stderr)
        return 3
    ra = float(h["RA_CENT"])
    dec = float(h["DEC_CENT"])
    glon, glat = gf.galactic(ra, dec)
    row = [
        key.rsplit("/", 1)[1], key, BASE + key, etag, size, last_mod, tile, h["VISIT"],
        repr(exptime), h["GRELEASE"], h["OBS-DATE"], h["RA_CENT"], h["DEC_CENT"],
        f"{glon:.3f}", f"{glat:.3f}", str(hb), hashlib.sha256(raw).hexdigest(),
    ]
    print("\t".join(row))
    return 0


def cmd_sep(argv):
    path, ra, dec = argv[0], float(argv[1]), float(argv[2])
    rows = gf.read_sources(path) if os.path.getsize(path) else []
    for r in rows:
        ra2, dec2 = float(r["ra_cent"]), float(r["dec_cent"])
        c = (math.sin(math.radians(dec)) * math.sin(math.radians(dec2))
             + math.cos(math.radians(dec)) * math.cos(math.radians(dec2))
             * math.cos(math.radians(ra - ra2)))
        if math.degrees(math.acos(max(-1.0, min(1.0, c)))) < 1.5:
            print(f"reject overlap with {r['name']}", file=sys.stderr)
            return 3
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1]
    sys.exit({"header": cmd_header, "sep": cmd_sep}[cmd](sys.argv[2:]))
