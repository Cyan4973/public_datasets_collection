#!/usr/bin/env python3
"""Classify IGS daily CRINEX files from 16 KiB gzip prefixes (discover.sh helper).

Input: a TSV (doy, filename, size_bytes, last_modified, etag, url) and the
directory holding the prefix files fetched by discover.sh. Output: sources.tsv
rows with the header facts and the selection decision:

* ``keep``            CRINEX 3.0, RINEX 3/4 obs, GPS D1C declared, and the
                      decoded prefix values are not on the 1/256 Hz grid
* ``no_gps_d1c``      the GPS SYS / # / OBS TYPES record has no D1C
                      (never substituted by D1W/D1X/D1L: different signals)
* ``coarse_lattice``  the decoded prefix D1C values lie on the 1/256 Hz
                      (3.90625 mHz) grid: at least 80% of >= 20 values, or all
                      of >= 8 values. The receiver quantises Doppler more
                      coarsely than the 0.001 Hz RINEX lattice. A fine-lattice
                      receiver puts ~27% of values on that grid by chance
                      (false-positive odds < 1e-4 per file); build.sh
                      re-applies the test to every full day.
* ``bad_header``      not CRINEX 3.0 / RINEX obs, or END OF HEADER not reached
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crxd1c  # noqa: E402

MIN_PREFIX_VALUES = 20
COARSE_FRACTION = 0.8
MIN_ALL_ON_GRID = 8


def on_grid_256(v: int) -> bool:
    x = v * 0.256
    return abs(x - round(x)) <= 0.128 + 1e-9


def classify(raw: bytes) -> dict:
    out = {"receiver_type": "", "rinex_version": "", "d1c_index": "", "prefix_g_values": "0",
           "prefix_frac256": "", "selection": "bad_header"}
    try:
        res = crxd1c.decode_observable(raw, "G", "D1C", allow_truncated=True)
    except crxd1c.CrxError as exc:
        msg = str(exc)
        if "D1C not declared" in msg or "system G not declared" in msg:
            out["selection"] = "no_gps_d1c"
        out["note"] = msg
        return out
    hdr = res["header"]
    out["receiver_type"] = hdr["receiver_type"]
    out["rinex_version"] = hdr["rinex_version"]
    out["d1c_index"] = str(res["obs_index"])
    # drop the last decoded epoch: its line may be cut by the prefix boundary
    series = res["series"]
    last = max((t for s in series.values() for t, _ in s), default=None)
    vals = [v for s in series.values() for t, v in s if t != last]
    out["prefix_g_values"] = str(len(vals))
    if vals:
        frac = sum(1 for v in vals if on_grid_256(v)) / len(vals)
        out["prefix_frac256"] = f"{frac:.3f}"
        if ((len(vals) >= MIN_PREFIX_VALUES and frac >= COARSE_FRACTION)
                or (len(vals) >= MIN_ALL_ON_GRID and frac == 1.0)):
            out["selection"] = "coarse_lattice"
            return out
    out["selection"] = "keep"
    return out


def main() -> None:
    listing, prefix_dir = sys.argv[1], sys.argv[2]
    cols = ["doy", "station", "filename", "size_bytes", "last_modified", "etag", "sha256", "receiver_type",
            "rinex_version", "d1c_index", "prefix_g_values", "prefix_frac256", "selection", "url"]
    print("\t".join(cols))
    for line in open(listing, encoding="utf-8"):
        doy, filename, size, modified, etag, url = line.rstrip("\n").split("\t")
        raw = open(os.path.join(prefix_dir, filename), "rb").read()
        c = classify(raw)
        # sha256 is left empty: BKG publishes no checksums (authoring-probe digests are pinned by hand)
        row = [doy, filename[:9], filename, size, modified, etag, "", c["receiver_type"], c["rinex_version"],
               c["d1c_index"], c["prefix_g_values"], c["prefix_frac256"], c["selection"], url]
        print("\t".join(row))


if __name__ == "__main__":
    main()
