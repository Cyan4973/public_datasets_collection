#!/usr/bin/env python3
"""Documentation of how selection.tsv was derived (not used by download/build/verify).

Reads the 22 per-asset LINDI JSON indexes fetched by discover.sh and prints,
per session, every SpikeWaveforms<k>/data array (spikes x channels x 32, HDF5
chunk count, compressed MB) and the shank arrays the selection rule picks:

  eligible = 8-channel SpikeWaveforms<k>/data arrays with at least 10,000
             spikes and decoded size (spikes x 512 bytes) <= 150,000,000;
  pick     = the smallest eligible array, plus up to 2 more eligible arrays
             whose decoded size is <= 60,000,000 bytes, smallest first.

On the published version 0.261104.0300 this picks 15 arrays from 9 sessions
(867,039,744 bytes); the other 13 sessions have no eligible array.

The lattice class of each session (lattice4 vs lattice1) is not in LINDI. It
was measured on 2026-12-20 from a 64 KiB range of the first chunk of every
shank in all 22 files: in BWRat17-121712, BWRat17-121912, BWRat18-020513,
BWRat20-101513 and BWRat21-121613 every probed code is a multiple of 4; in the
other 17 sessions the gcd of the codes is 1. spk.py inventory re-checks the
lattice of every selected array on the full data. LINDI chunk offsets are
third-party; the recipe re-derives them with its own HDF5 walk (meta-plan).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

MIN_SPIKES = 10000
MAX_BYTES = 150_000_000
MAX_EXTRA = 2
MAX_EXTRA_BYTES = 60_000_000
ROW_BYTES = 8 * 32 * 2


def main() -> int:
    root = Path(sys.argv[1])
    listing = json.loads((root / "assets_listing.json").read_text())
    total_bytes = total_arrays = 0
    for asset in listing["results"]:
        refs = json.loads((root / "lindi" / f"{asset['asset_id']}.json").read_text())["refs"]
        arrays = []
        for key, zarray in refs.items():
            match = re.fullmatch(r"processing/ecephys/SpikeWaveforms(\d+)/data/\.zarray", key)
            if not match:
                continue
            shank = int(match.group(1))
            zarray = json.loads(zarray) if isinstance(zarray, str) else zarray
            prefix = f"processing/ecephys/SpikeWaveforms{shank}/data/"
            chunks = [v for k, v in refs.items() if k.startswith(prefix) and not k.rsplit("/", 1)[1].startswith(".")]
            arrays.append((shank, zarray["shape"], len(chunks), sum(c[2] for c in chunks)))
        arrays.sort()
        eligible = sorted((a for a in arrays if a[1][1] == 8 and a[1][0] >= MIN_SPIKES
                           and a[1][0] * ROW_BYTES <= MAX_BYTES), key=lambda a: (a[1][0], a[0]))
        picks = []
        if eligible:
            picks = [eligible[0]] + [a for a in eligible[1:] if a[1][0] * ROW_BYTES <= MAX_EXTRA_BYTES][:MAX_EXTRA]
        table = " ".join(f"{s}:{n[0]}x{n[1]}x{n[2]}/{c}ch={b / 1e6:.1f}MB" for s, n, c, b in arrays)
        if picks:
            verdict = "pick " + ",".join(f"shank{a[0]}({a[1][0] * ROW_BYTES} B)" for a in picks)
            total_bytes += sum(a[1][0] * ROW_BYTES for a in picks)
            total_arrays += len(picks)
        else:
            verdict = "skip (no 8-channel array of >= 10,000 spikes and <= 150 MB)"
        print(f"{asset['path']}\t{verdict}\t{table}")
    print(f"total arrays={total_arrays} bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
