#!/usr/bin/env python3
"""Self-test of odim_h5.py + phidp.py on synthetic ODIM-like HDF5 volumes.

Checks byte-exact recovery of PHIDP codes (odd dims, cropped edge chunks,
two-level out-of-order chunk B-tree, split object headers, PHIDP stored under
different data<k> indexes per sweep) and that deviations are rejected: wrong
sweep signature, wrong gain, shuffle filter, big-endian datatype, wrong radar.
"""
from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from odim_h5 import H5Error
from phidp import code_stats, extract_volume
from synth_odim import make_volume

SIG = ((0.5, 9, 23), (2.0, 7, 13), (45.0, 5, 6))


def values_for(seed: int):
    rng = random.Random(seed)
    out = []
    for _el, nrays, nbins in SIG:
        out.append([0 if rng.random() < 0.4 else rng.randrange(1, 65536) for _ in range(nrays * nbins)])
    return out


def expect_fail(label: str, raw: bytes, **kw) -> None:
    try:
        extract_volume(raw, expected_sig=SIG, **kw)
    except H5Error as exc:
        print(f"ok reject {label}: {exc}")
        return
    raise SystemExit(f"FAIL: {label} was not rejected")


def main() -> None:
    vals = values_for(1)
    raw = make_volume(SIG, vals, phidp_index={1: 3, 2: 1, 3: 4})
    payload, sweeps = extract_volume(raw, expected_sig=SIG)
    flat = [v for sweep in vals for v in sweep]
    if payload != struct.pack(f"<{len(flat)}H", *flat):
        raise SystemExit("FAIL: decoded PHIDP payload differs from synthetic input")
    if [s["moment"] for s in sweeps] != ["data3", "data1", "data4"]:
        raise SystemExit(f"FAIL: PHIDP moment selection {sweeps}")
    st = code_stats(payload)
    if st["value_count"] != len(flat) or st["undetect_count"] != flat.count(0):
        raise SystemExit(f"FAIL: stats {st}")
    print(f"ok decode {len(flat)} codes, {len(raw)} byte synthetic file, moments "
          f"{[s['moment'] for s in sweeps]}")

    # Chunk shape that divides nothing, and a single-chunk-per-sweep case.
    for cs in ((2, 5), (20, 20)):
        raw2 = make_volume(SIG, vals, cshape=cs)
        if extract_volume(raw2, expected_sig=SIG)[0] != payload:
            raise SystemExit(f"FAIL: chunk shape {cs}")
        print(f"ok chunk shape {cs}")

    try:
        extract_volume(raw, expected_sig=SIG[:2])
        raise SystemExit("FAIL: sweep-count mismatch not rejected")
    except H5Error as exc:
        print(f"ok reject sweep count: {exc}")
    try:
        extract_volume(raw, expected_sig=((0.5, 9, 23), (2.0, 7, 14), (45.0, 5, 6)))
        raise SystemExit("FAIL: gate-count mismatch not rejected")
    except H5Error as exc:
        print(f"ok reject gate count: {exc}")
    expect_fail("gain", make_volume(SIG, vals, gain=0.01))
    expect_fail("shuffle", make_volume(SIG, vals, shuffle=True))
    expect_fail("big-endian", make_volume(SIG, vals, big=True))
    expect_fail("radar", make_volume(SIG, vals, source="WMO:02000,NOD:fivih"))
    expect_fail("truncated", raw[:-100])
    print("selftest passed")


if __name__ == "__main__":
    sys.exit(main())
