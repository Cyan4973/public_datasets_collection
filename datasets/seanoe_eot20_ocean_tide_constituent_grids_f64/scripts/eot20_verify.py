#!/usr/bin/env python3
"""Independent verification of the EOT20 ocean-tide amplitude samples.

For every constituent the source NetCDF member is decoded again (amplitude,
real and imag), the |lat| <= 66 window is re-derived from the latitude axis,
and the sample must equal the source amplitude rows byte for byte.  The
amplitude is cross-checked against hypot(real, imag) cell by cell (the
in-phase/quadrature components stored next to it), the fill policy (0.0 only
where real = imag = 0, share <= 0.5) is re-checked, and constant, duplicate or
degenerate samples are rejected.  Index rows and manifest totals must match
the realized files.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import tomllib
import zipfile
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import eot20_nc  # noqa: E402
from eot20_archive import CONSTITUENTS, member_name  # noqa: E402

DATASET_ID = "seanoe_eot20_ocean_tide_constituent_grids_f64"
SERIES_ID = "eot20_ocean_tide_amplitude_f64"
NROWS = 1057
NCOLS = 2881
VALUES = NROWS * NCOLS
REL_TOL = 1e-6
ABS_TOL = 1e-9
MAX_ZERO_SHARE = 0.5
MIN_DISTINCT = 100_000
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def f64(data: bytes) -> array:
    values = array("d")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def fail(message: str) -> None:
    raise SystemExit(f"verify FAILED: {message}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inner", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    data_root = args.data_root.resolve()
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if [r.get("constituent") for r in rows] != list(CONSTITUENTS):
        fail(f"index constituents {[r.get('constituent') for r in rows]} != {list(CONSTITUENTS)}")
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in series_dir.iterdir())
    if on_disk != sorted(f"{c}.f64" for c in CONSTITUENTS):
        fail(f"unexpected sample files {on_disk}")
    hashes = set()
    total_bytes = 0
    total_zero = 0
    with zipfile.ZipFile(args.inner) as zf:
        for row in rows:
            c = row["constituent"]
            for key in REQUIRED:
                if key not in row:
                    fail(f"{c}: index row lacks {key}")
            expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
                      "endianness": "little", "element_size_bytes": 8, "value_count": VALUES,
                      "sample_size_bytes": VALUES * 8, "float_format": "ieee754",
                      "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{c}.f64"}
            for key, value in expect.items():
                if row.get(key) != value:
                    fail(f"{c}: index {key}={row.get(key)!r} != {value!r}")
            sample = (data_root / row["sample_path"]).read_bytes()
            if len(sample) != VALUES * 8:
                fail(f"{c}: sample size {len(sample)}")
            digest = hashlib.sha256(sample).hexdigest()
            if digest != row["sha256"]:
                fail(f"{c}: sha256 differs from index")
            if digest in hashes:
                fail(f"{c}: duplicate sample content")
            hashes.add(digest)

            decoded = eot20_nc.decode_file(zf.read(member_name(c)), c, ("amplitude", "real", "imag"))
            lat = decoded["lat"]
            window = [i for i, v in enumerate(lat) if -66.0 <= v <= 66.0]
            lo, hi = window[0], window[-1] + 1
            if hi - lo != NROWS or lat[lo] != -66.0 or lat[hi - 1] != 66.0 or len(window) != NROWS:
                fail(f"{c}: latitude window {lo}..{hi}")
            if decoded["lon"][0] != 0.0 or decoded["lon"][-1] != 360.0:
                fail(f"{c}: longitude axis endpoints")
            start, end = lo * NCOLS * 8, hi * NCOLS * 8
            if decoded["amplitude"][start:end] != sample:
                fail(f"{c}: sample differs from the source amplitude rows {lo}..{hi}")
            amp = f64(sample)
            re = f64(decoded["real"][start:end])
            im = f64(decoded["imag"][start:end])
            zeros = 0
            worst = 0.0
            mask_mismatch = 0
            vmin, vmax = math.inf, -math.inf
            for a, x, y in zip(amp, re, im):
                if not math.isfinite(a) or a < 0.0:
                    fail(f"{c}: non-finite or negative amplitude {a!r}")
                if a < vmin:
                    vmin = a
                if a > vmax:
                    vmax = a
                if a == 0.0:
                    zeros += 1
                    if x != 0.0 or y != 0.0:
                        mask_mismatch += 1
                    continue
                h = math.hypot(x, y)
                err = abs(a - h)
                if err > ABS_TOL + REL_TOL * a:
                    fail(f"{c}: amplitude {a!r} != hypot(real, imag) {h!r}")
                if a and err / a > worst:
                    worst = err / a
            if mask_mismatch:
                fail(f"{c}: {mask_mismatch} fill cells carry nonzero real/imag")
            share = zeros / VALUES
            if share > MAX_ZERO_SHARE:
                fail(f"{c}: fill share {share:.4f} > {MAX_ZERO_SHARE}")
            if row["zero_count"] != zeros:
                fail(f"{c}: index zero_count {row['zero_count']} != {zeros}")
            if row["min"] != vmin or row["max"] != vmax:
                fail(f"{c}: index min/max {row['min']}/{row['max']} != stored {vmin}/{vmax}")
            if vmax <= vmin:
                fail(f"{c}: constant sample")
            distinct = len(set(amp[::7]))
            if distinct < MIN_DISTINCT:
                fail(f"{c}: only {distinct} distinct values in a 1/7 subsample")
            total_bytes += len(sample)
            total_zero += zeros
            print(f"verified constituent={c} zero_share={share:.4f} min={vmin} max={vmax:.4f} "
                  f"distinct_1of7={distinct} max_rel_hypot_err={worst:.3e}", flush=True)
    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest lacks the primary series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != "
             f"{len(rows)}/{total_bytes}")
    print(f"verify_ok=1 samples={len(rows)} total_bytes={total_bytes} "
          f"overall_zero_share={total_zero / (len(rows) * VALUES):.4f}")


if __name__ == "__main__":
    main()
