#!/usr/bin/env python3
"""Independent verification of the PIONIER Fowler fringe-scan samples.

Decode path independent of build.py: gzip -dc (instead of the pure-python LZW decoder), an
own minimal FITS card reader (instead of pionier_fits.py), and struct row unpacking (instead
of array strided slices). For every exposure the re-derived sample must be byte-identical to
the stored one. Then the quality policy is re-checked from the stored little-endian int16
values, and index rows, pins, plan and manifest totals are cross-checked.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import struct
import subprocess
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "eso_vlti_pionier_picnic_raw_fowler_fringe_scan_codes_i16"
SERIES_ID = "pionier_fowler_central_pixel_codes_i16"
N_OUT, N_ROWS, NSAMP, ROW_BYTES = 24, 51200, 4, 658
VALUE_COUNT = N_OUT * N_ROWS * NSAMP
FLOOR_LO, FLOOR_HI = -30000, -22000
MIN_DISTINCT_PER_OUTPUT = 256
MIN_SCAN_RAMP = 100
SCAN_ROWS = 512
MAX_RAIL_FRACTION = 0.001


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def headers(buf: bytes):
    """Yield (cards dict, data_start, data_len) for every HDU; cards keep raw value text."""
    pos = 0
    while pos < len(buf):
        cards = {}
        while True:
            blk = buf[pos : pos + 2880]
            if len(blk) != 2880:
                fail("truncated FITS header")
            pos += 2880
            end = False
            for i in range(0, 2880, 80):
                c = blk[i : i + 80].decode("ascii", "replace")
                if c[:8] == "END     ":
                    end = True
                    break
                m = re.match(r"^(?:HIERARCH )?([A-Z0-9_\- ]+?)\s*=\s*('(?:[^']|'')*'|[^/]*)", c)
                if m:
                    v = m.group(2).strip()
                    cards.setdefault(m.group(1).strip(), v.strip("'").strip() if v.startswith("'") else v)
            if end:
                break
        naxis = int(cards.get("NAXIS", "0"))
        size = 0
        if naxis:
            size = abs(int(cards["BITPIX"])) // 8
            for k in range(1, naxis + 1):
                size *= int(cards[f"NAXIS{k}"])
            size += int(cards.get("PCOUNT", "0"))
        yield cards, pos, size
        pos += -(-size // 2880) * 2880


def rederive(fits: bytes) -> tuple[bytes, dict]:
    hdus = list(headers(fits))
    prim = hdus[0][0]
    want = {"INSTRUME": "PIONIER", "ESO DPR TYPE": "FRINGE,OBJECT", "ESO DET READOUT MODE": "FOWLER",
            "ESO DET READOUT NSAMPPIX": "4", "ESO INS OPTI3 NAME": "SMALL", "ESO DET NDIT": "100",
            "ESO DET SCAN NREADS": "512", "ESO DET SAT": "F"}
    for k, v in want.items():
        if prim.get(k) != v:
            fail(f"primary {k}={prim.get(k)!r}")
    img = [h for h in hdus if h[0].get("EXTNAME") == "IMAGING_DATA"]
    if len(img) != 1:
        fail("IMAGING_DATA count")
    cards, start, size = img[0]
    if (cards.get("NAXIS1"), cards.get("NAXIS2"), cards.get("TFIELDS")) != ("658", "51200", "30"):
        fail("IMAGING_DATA geometry")
    for n in range(1, N_OUT + 1):
        i = n + 6
        if cards.get(f"TTYPE{i}") != f"DATA{n}" or cards.get(f"TFORM{i}") != "12I" \
                or cards.get(f"TDIM{i}", "").replace(" ", "") != "(1,3,4)" or f"TZERO{i}" in cards or f"TSCAL{i}" in cards:
            fail(f"DATA{n} column definition")
    width = 0
    for i in range(1, 7):
        m = re.fullmatch(r"(\d*)([JDEI])", cards.get(f"TFORM{i}", ""))
        if not m:
            fail(f"lead column {i}")
        width += int(m.group(1) or 1) * {"J": 4, "D": 8, "E": 4, "I": 2}[m.group(2)]
    if width != 82:
        fail("lead width")
    per = [[array("h") for _ in range(N_OUT)] for _ in range(1)][0]
    unpack = struct.Struct(">288h").unpack_from
    for r in range(N_ROWS):
        v = unpack(fits, start + r * ROW_BYTES + width)
        for n in range(N_OUT):
            b = 12 * n + 1
            per[n].extend((v[b], v[b + 3], v[b + 6], v[b + 9]))
    out = array("h")
    for p in per:
        out.extend(p)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes(), {"date_obs": prim.get("DATE-OBS", "").strip()}


def check_quality(blob: bytes, dp: str) -> dict:
    vals = array("h")
    vals.frombytes(blob)
    if sys.byteorder != "little":
        vals.byteswap()
    rails = vals.count(-32768) + vals.count(32767)
    if rails > MAX_RAIL_FRACTION * len(vals):
        fail(f"{dp}: {rails} ADC rail codes exceed the 0.1% limit")
    per = N_ROWS * NSAMP
    floors, ramps = [], []
    for n in range(N_OUT):
        s = vals[n * per : (n + 1) * per]
        lo = min(s)
        if lo < FLOOR_LO or lo > FLOOR_HI:
            fail(f"{dp}: DATA{n + 1} minimum {lo} outside reset pedestal band")
        if len(set(s)) < MIN_DISTINCT_PER_OUTPUT:
            fail(f"{dp}: DATA{n + 1} degenerate")
        # read 0 of every row; per scan of 512 rows: last minus first
        r0 = s[0::NSAMP]
        rr = sorted(r0[k * SCAN_ROWS + SCAN_ROWS - 1] - r0[k * SCAN_ROWS] for k in range(N_ROWS // SCAN_ROWS))
        ramp = rr[len(rr) // 2]
        if ramp < MIN_SCAN_RAMP:
            fail(f"{dp}: DATA{n + 1} median scan ramp {ramp} (no flux)")
        floors.append(lo)
        ramps.append(ramp)
    return {"min": min(floors), "max": max(vals), "ramp_min": min(ramps), "rail_codes": rails}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    with open(args.recipe / "sources.tsv", newline="", encoding="utf-8") as h:
        sources = list(csv.DictReader(h, delimiter="\t"))
    with open(root / "downloads" / DATASET_ID / "download_plan.tsv", newline="", encoding="utf-8") as h:
        plan = {r["dp_id"]: r for r in csv.DictReader(h, delimiter="\t")}
    idx = [json.loads(l) for l in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
    manifest = tomllib.loads((args.recipe / "manifest.toml").read_text())
    if len(idx) != len(sources):
        fail(f"index rows {len(idx)} != pinned exposures {len(sources)}")
    shas = set()
    total = 0
    for src, row in zip(sources, idx):
        dp = src["dp_id"]
        if row["dp_id"] != dp:
            fail(f"index order: {row['dp_id']} vs {dp}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                  "endianness": "little", "element_size_bytes": 2, "value_count": VALUE_COUNT,
                  "sample_size_bytes": 2 * VALUE_COUNT,
                  "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{dp.replace(':', '-')}.i16"}
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{dp}: index {k}={row.get(k)!r}, expected {v!r}")
        blob = (root / row["sample_path"]).read_bytes()
        if len(blob) != 2 * VALUE_COUNT or hashlib.sha256(blob).hexdigest() != row["sha256"]:
            fail(f"{dp}: sample size/sha256 differs from index")
        if row["sha256"] in shas:
            fail(f"{dp}: duplicate sample")
        shas.add(row["sha256"])
        zpath = root / "downloads" / DATASET_ID / "raw" / f"{dp}.fits.Z"
        if zpath.stat().st_size != int(src["size_bytes"]):
            fail(f"{dp}: .Z size differs from pin")
        fits = subprocess.run(["gzip", "-dc", str(zpath)], check=True, capture_output=True).stdout
        if hashlib.sha256(fits).hexdigest() != plan[dp]["fits_sha256"] or row["source_fits_sha256"] != plan[dp]["fits_sha256"]:
            fail(f"{dp}: decompressed FITS sha256 differs from plan/index")
        again, meta = rederive(fits)
        del fits
        if again != blob:
            fail(f"{dp}: independent re-derivation differs from the stored sample")
        q = check_quality(blob, dp)
        if q["min"] != row["min"] or q["max"] != row["max"] or q["ramp_min"] != row["ramp_min"] or q["rail_codes"] != row["rail_codes"]:
            fail(f"{dp}: index min/max/ramp differ from stored values")
        total += len(blob)
        print(f"ok {dp} {meta['date_obs']} min={q['min']} max={q['max']} ramp_min={q['ramp_min']}", flush=True)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(idx) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(idx)}/{total}")
    print(f"verify_ok samples={len(idx)} total_size_bytes={total} values={len(idx) * VALUE_COUNT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
