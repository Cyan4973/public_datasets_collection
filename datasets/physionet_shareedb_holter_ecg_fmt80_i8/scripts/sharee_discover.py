#!/usr/bin/env python3
"""Author-time selection for physionet_shareedb_holter_ecg_fmt80_i8 (not run by
download/build/verify).

Usage (headers fetched with curl into a scratch directory first, e.g.
  B=https://physionet-open.s3.amazonaws.com/shareedb/1.0.0
  curl -sS -o DIR/RECORDS $B/RECORDS
  for r in $(cat DIR/RECORDS); do curl -sS -o DIR/$r.hea $B/$r.hea; done):

  python3 scripts/sharee_discover.py DIR

Walks RECORDS in order, tallies header calibrations, keeps records with
3 signals, 128 Hz, all format 80 in <rec>.dat, gain 35(-5)/mV, 8-bit ADC,
ADC zero 0, names III/V3/V5, and prints every SELECTION_STRIDE-th of them,
which must equal the pinned list in sharee_pins.py. Release snapshot
(2026-12-23): 139 records; 48 at 35(-5)/mV, 75 at 36(-5)/mV, 16 at
39(-5)/mV; no other differences in geometry, format or lead order.
"""
from __future__ import annotations

import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sharee_pins as P  # noqa: E402


def main() -> int:
    d = Path(sys.argv[1])
    records = (d / "RECORDS").read_text().split()
    tally = collections.Counter()
    keep = []
    for rec in records:
        lines = [ln for ln in (d / f"{rec}.hea").read_text().splitlines() if ln.strip() and not ln.startswith("#")]
        head = lines[0].split()
        sigs = [ln.split() for ln in lines[1:]]
        key = (head[1], head[2], tuple((s[1], s[2], s[3], s[4], " ".join(s[8:])) for s in sigs))
        tally[key] += 1
        ok = (head[1] == "3" and head[2] == P.SAMPLING_HZ and len(sigs) == 3
              and all(s[0] == f"{rec}.dat" and s[1] == "80" and s[2] == P.GAIN_STRING and s[3] == P.ADC_RES
                      and s[4] == P.ADC_ZERO for s in sigs)
              and tuple(" ".join(s[8:]) for s in sigs) == P.SIGNAL_NAMES)
        if ok:
            keep.append(rec)
    for key, n in tally.most_common():
        print(n, key)
    sel = keep[:: P.SELECTION_STRIDE]
    print(f"gain-35 records: {len(keep)}; selected: {len(sel)}")
    print(" ".join(sel))
    pinned = [r[0] for r in P.RECORDS]
    print("matches pins" if sel == pinned and keep == P.GAIN35_RECORDS else "DIFFERS FROM PINS")
    return 0 if sel == pinned else 1


if __name__ == "__main__":
    sys.exit(main())
