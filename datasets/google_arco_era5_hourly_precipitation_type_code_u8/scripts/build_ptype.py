#!/usr/bin/env python3
"""Build uint8 ERA5 ptype code fields from local ARCO-ERA5 Zarr chunks.

usage: build_ptype.py DATA_ROOT DATASET_ID CHUNK_PLAN
"""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import struct
import sys
from array import array
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blosc1  # noqa: E402

SERIES_ID = "era5_ptype_code_u8"
ALLOWED_CODES = (0, 1, 3, 5, 6, 7, 8, 12)  # ECMWF GRIB code table 4.201 values ERA5 ptype uses
NLAT, NLON = 721, 1440
NVAL = NLAT * NLON
TIME_CHUNK = 67706
ORIGIN = datetime(1900, 1, 1, tzinfo=timezone.utc)
TOL = 1e-3


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def load_plan(path: Path) -> list[dict]:
    return list(csv.DictReader(path.open(encoding="utf-8", newline=""), delimiter="\t"))


def read_obj(zroot: Path, row: dict) -> bytes:
    p = zroot / row["kind"] / row["key"]
    if not p.is_file():
        fail(f"missing local object {p}")
    data = p.read_bytes()
    if len(data) != int(row["size_bytes"]) or hashlib.md5(data).hexdigest() != row["md5_hex"]:
        fail(f"identity mismatch for {p}")
    return data


def code_map(raw: bytes) -> tuple[dict[int, int], dict[int, float]]:
    """Map each distinct float32 bit pattern to its ptype code; enforce the 1:1 rule."""
    bits = array("I")
    bits.frombytes(raw)
    if sys.byteorder != "little":
        bits.byteswap()
    distinct = set(bits)
    mapping: dict[int, int] = {}
    reps: dict[int, float] = {}
    for b in distinct:
        v = struct.unpack("<f", struct.pack("<I", b))[0]
        if v != v:
            fail(f"NaN (fill) value present, bit pattern 0x{b:08x}")
        c = int(round(v))
        if abs(v - c) > TOL or c not in ALLOWED_CODES:
            fail(f"value {v!r} does not map onto an allowed ptype code")
        if c in reps:
            fail(f"code {c} has two float representations {reps[c]!r} and {v!r}")
        reps[c] = v
        mapping[b] = c
    return mapping, reps


def main() -> None:
    data_root, dataset_id, plan_path = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    dl = data_root / "downloads" / dataset_id
    zroot = dl / "zarr"
    out_dir = data_root / "samples" / dataset_id / SERIES_ID
    index_dir = data_root / "index" / dataset_id
    filt_dir = data_root / "filtered" / dataset_id
    plan = load_plan(plan_path)

    meta = json.loads((dl / "zmetadata.json").read_text(encoding="utf-8"))["metadata"]
    stop = meta[".zattrs"]["valid_time_stop"]
    za = meta["precipitation_type/.zarray"]
    if za["chunks"] != [1, NLAT, NLON] or za["dtype"] != "<f4":
        fail("unexpected precipitation_type layout")
    stop_dt = datetime.fromisoformat(stop).replace(tzinfo=timezone.utc) + timedelta(hours=23)

    # coordinates: latitude 90..-90 and longitude 0..359.75 at 0.25 degrees
    by_kind: dict[str, list[dict]] = {}
    for r in plan:
        by_kind.setdefault(r["kind"], []).append(r)
    lat = struct.unpack(f"<{NLAT}f", blosc1.decompress(read_obj(zroot, by_kind["latitude"][0])))
    lon = struct.unpack(f"<{NLON}f", blosc1.decompress(read_obj(zroot, by_kind["longitude"][0])))
    if any(abs(lat[i] - (90.0 - 0.25 * i)) > 1e-4 for i in range(NLAT)):
        fail("latitude coordinate is not 90..-90 step -0.25")
    if any(abs(lon[i] - 0.25 * i) > 1e-4 for i in range(NLON)):
        fail("longitude coordinate is not 0..359.75 step 0.25")

    # time coordinate: value at position i must equal i hours since 1900-01-01
    times: dict[int, tuple[int, ...]] = {}
    for r in by_kind["time"]:
        raw = blosc1.decompress(read_obj(zroot, r))
        if len(raw) != TIME_CHUNK * 8:
            fail(f"time chunk {r['key']} decoded to {len(raw)} bytes")
        times[int(r["key"])] = struct.unpack(f"<{TIME_CHUNK}q", raw)

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    rows_out = []
    stats_out = []
    total = Counter()
    prev = None
    for r in by_kind["precipitation_type"]:
        ti = int(r["key"].split(".")[0])
        if r["key"] != f"{ti}.0.0":
            fail(f"bad chunk key {r['key']}")
        if prev is not None and ti - prev != 3701:
            fail(f"stride break at {ti}")
        prev = ti
        tchunk = times.get(ti // TIME_CHUNK)
        if tchunk is None or tchunk[ti % TIME_CHUNK] != ti:
            fail(f"time coordinate mismatch at index {ti}")
        vt = ORIGIN + timedelta(hours=ti)
        if vt.strftime("%Y-%m-%dT%H:00:00Z") != r["valid_time_utc"]:
            fail(f"plan valid_time mismatch at {ti}")
        if vt > stop_dt or vt.year < 1940:
            fail(f"{vt} outside final-ERA5 window (valid_time_stop {stop})")
        data = read_obj(zroot, r)
        hdr = blosc1.header(data)
        if (hdr["typesize"], hdr["nbytes"]) != (4, NVAL * 4):
            fail(f"unexpected Blosc header {hdr} at {ti}")
        st: dict = {}
        raw = blosc1.decompress(data, stats=st)
        mapping, reps = code_map(raw)
        bits = array("I")
        bits.frombytes(raw)
        if sys.byteorder != "little":
            bits.byteswap()
        out = bytes(map(mapping.__getitem__, bits))
        if len(out) != NVAL:
            fail("output length mismatch")
        counts = Counter(out)
        if len(counts) < 2:
            fail(f"constant field at {vt}")
        top = max(counts.values()) / NVAL
        if top >= 0.8:
            fail(f"degenerate field at {vt}: one code covers {top:.3f}")
        name = f"era5_ptype_{vt.strftime('%Y%m%dT%H')}Z.u8"
        path = out_dir / name
        path.write_bytes(out)
        total.update(counts)
        rel = path.relative_to(data_root).as_posix()
        rows_out.append({
            "dataset_id": dataset_id,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": NVAL,
            "value_count": NVAL,
            "shape": [NLAT, NLON],
            "axes": ["latitude", "longitude"],
            "time_index_hours_since_1900": ti,
            "valid_time_utc": r["valid_time_utc"],
            "source_object": f"precipitation_type/{r['key']}",
            "source_md5": r["md5_hex"],
            "source_generation": r["generation"],
            "min": min(counts),
            "max": max(counts),
            "codes_observed": sorted(counts),
            "sha256": hashlib.sha256(out).hexdigest(),
        })
        stats_out.append({
            "valid_time_utc": r["valid_time_utc"],
            "code_counts": {str(k): counts[k] for k in sorted(counts)},
            "source_float_representation": {str(k): repr(reps[k]) for k in sorted(reps)},
            "blosc_streams": st,
            "top_code_fraction": round(top, 6),
        })
        print(f"sample {name} codes={sorted(counts)} zero_frac={counts.get(0, 0) / NVAL:.4f}")

    if len(rows_out) != len(by_kind["precipitation_type"]) or not rows_out:
        fail(f"expected {len(by_kind['precipitation_type'])} samples, built {len(rows_out)}")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as f:
        for row in rows_out:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": dataset_id,
        "series_id": SERIES_ID,
        "sample_count": len(rows_out),
        "total_size_bytes": NVAL * len(rows_out),
        "first_valid_time": rows_out[0]["valid_time_utc"],
        "last_valid_time": rows_out[-1]["valid_time_utc"],
        "zarr_valid_time_stop": stop,
        "zarr_valid_time_stop_era5t": meta[".zattrs"].get("valid_time_stop_era5t"),
        "aggregate_code_fraction": {str(k): round(total[k] / (NVAL * len(rows_out)), 6) for k in sorted(total)},
        "samples": stats_out,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(f"built samples={len(rows_out)} bytes={NVAL * len(rows_out)} "
          f"aggregate={summary['aggregate_code_fraction']}")


if __name__ == "__main__":
    main()
