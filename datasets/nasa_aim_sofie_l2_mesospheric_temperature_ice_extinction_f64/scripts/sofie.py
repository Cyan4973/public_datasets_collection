#!/usr/bin/env python3
"""AIM SOFIE Level-2 v1.3 daily netCDF-3 files -> raw little-endian float64 samples.

Subcommands:
  check-license HTML          NASA Science Data license page must state CC0.
  etag FILE ETAG              exit 0 iff the MD5 of FILE equals the single-part S3 ETag.
  validate --file F --day D   structural + identity check of one daily file.
  build --recipe-dir DIR --data-root DIR
                              emit samples + index from local files only.

Data facts relied on (checked per file, fatal otherwise): netCDF-3 classic or
64-bit-offset; global attributes Title='SOFIE Level2', Mission='AIM',
DP_Type='Level2', DP_Version='01.3'; dimensions event (unlimited) and
altitude = 736; non-record variable Altitude double[736] byte-identical to the
pinned grid (150.0 km down to 3.0 km in 0.2 km steps, SHA-256 below); the
record variable Date (int) contains the file-name day and every event's Date is
within +-1 calendar day of it (orbit grouping lets the last events of a file
fall on the next UT day);
Temperature and Extinction_3064 are double (event, altitude) record variables
with units 'K' / '1/km', valid_min '0', valid_max '1000' and fill_value
-1e24; at least one event.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nc3  # noqa: E402

DATASET_ID = "nasa_aim_sofie_l2_mesospheric_temperature_ice_extinction_f64"
N_ALT = 736
FILL = -1e24
EXT_FLOOR = 1e-14
FILL_SKIP_SHARE = 0.80

# series_id -> (netCDF variable, units, lower bound for non-fill values (inclusive), upper bound)
SERIES = {
    "sofie_temperature_f64": ("Temperature", "K", 0.0, 1000.0),
    "sofie_extinction_3064_f64": ("Extinction_3064", "1/km", 0.0, 1000.0),
}


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def expected_altitude_bytes() -> bytes:
    # 150.0, 149.8, ..., 3.0 as written by the SOFIE pipeline: round(150 - 0.2 i, 1)
    vals = [round(150.0 - 0.2 * i, 1) for i in range(N_ALT)]
    return struct.pack(f">{N_ALT}d", *vals)


def yday_shift(day: str, k: int) -> str:
    """YYYYDDD shifted by k calendar days."""
    import datetime
    d = datetime.date(int(day[:4]), 1, 1) + datetime.timedelta(days=int(day[4:]) - 1 + k)
    return f"{d.year:04d}{d.timetuple().tm_yday:03d}"


def open_day(path: str, day: str):
    nc = nc3.parse(path)
    g = nc.gattrs
    want = {"Title": "SOFIE Level2", "Mission": "AIM", "DP_Type": "Level2", "DP_Version": "01.3"}
    for k, v in want.items():
        if g.get(k) != v:
            raise nc3.NC3Error(f"global attribute {k}={g.get(k)!r}, expected {v!r}")
    dims = dict(nc.dims)
    if dims.get("altitude") != N_ALT:
        raise nc3.NC3Error(f"altitude dimension {dims.get('altitude')} != {N_ALT}")
    if nc.unlimited_dimid < 0 or nc.dims[nc.unlimited_dimid][0] != "event":
        raise nc3.NC3Error("unlimited dimension is not 'event'")
    if nc.numrecs < 1:
        raise nc3.NC3Error("no events")
    alt = nc.var("Altitude")
    if alt.is_record or alt.nc_type != 6 or alt.shape != [N_ALT]:
        raise nc3.NC3Error("Altitude is not a fixed double[736] variable")
    with open(path, "rb") as fh:
        if nc.read_bytes(fh, "Altitude") != expected_altitude_bytes():
            raise nc3.NC3Error("Altitude grid differs from the pinned 150.0..3.0 km / 0.2 km grid")
        dates = nc.read_values(fh, "Date")
    # A daily file groups events by orbit, so its last events can carry the next
    # UT day (observed: SOFIE_Level2_2007334 holds Date 2007334 and 2007335).
    # Require the file day to be present and every Date within +-1 calendar day.
    allowed = {int(yday_shift(day, k)) for k in (-1, 0, 1)}
    if int(day) not in dates or any(d not in allowed for d in dates):
        raise nc3.NC3Error(f"Date values {sorted(set(dates))} inconsistent with file day {day}")
    for sid, (var, units, lo, hi) in SERIES.items():
        v = nc.var(var)
        if not v.is_record or v.nc_type != 6 or v.shape != [0, N_ALT]:
            raise nc3.NC3Error(f"{var} is not a double (event, altitude) record variable")
        a = v.attrs
        if a.get("units") != units or a.get("valid_min") != "0" or a.get("valid_max") != "1000" \
                or a.get("fill_value") != [FILL]:
            raise nc3.NC3Error(f"{var}: unexpected attributes {a}")
    return nc


def read_series(nc, path: str, var: str) -> bytes:
    with open(path, "rb") as fh:
        return nc.read_bytes(fh, var)


def series_stats(be: bytes, lo: float, hi: float, var: str) -> dict:
    n = len(be) // 8
    vals = struct.unpack(f">{n}d", be)
    fill = floor = six = f32 = 0
    for x in vals:
        if x == FILL:
            fill += 1
            continue
        if not math.isfinite(x):
            raise nc3.NC3Error(f"{var}: non-finite value {x}")
        if not (lo <= x <= hi):
            raise nc3.NC3Error(f"{var}: value {x} outside [{lo}, {hi}]")
        if x == EXT_FLOOR:
            floor += 1
        if float(f"{x:.6g}") == x:
            six += 1
        if struct.unpack("<f", struct.pack("<f", x))[0] == x:
            f32 += 1
    return {"vals": vals, "fill": fill, "floor": floor, "six": six, "f32": f32}


def cmd_check_license(path: Path) -> None:
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", path.read_text(errors="replace")))
    needles = ["data that is provided from a NASA-led mission",
               "are licensed as Creative Commons Zero",
               "There are no restrictions on the usage of these data"]
    for n in needles:
        if n not in text:
            fail(f"license page lacks {n!r}")
    print("license ok: NASA Science Data license page states CC0 for NASA-led mission data")


def cmd_etag(path: str, etag: str) -> int:
    if not re.fullmatch(r"[0-9a-f]{32}", etag):
        fail(f"not a single-part ETag: {etag}")
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return 0 if h.hexdigest() == etag else 1


def cmd_validate(path: str, day: str) -> None:
    try:
        nc = open_day(path, day)
        for sid, (var, units, lo, hi) in SERIES.items():
            series_stats(read_series(nc, path, var), lo, hi, var)
    except nc3.NC3Error as exc:
        fail(f"{path}: {exc}")
    print(f"valid: {os.path.basename(path)} netCDF-3 v{nc.version}, {nc.numrecs} events, "
          f"{len(nc.variables)} variables")


def read_sources(recipe_dir: Path) -> list:
    rows = []
    with open(recipe_dir / "sources.tsv", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["day", "key", "size_bytes", "s3_etag", "last_modified"]:
            fail("sources.tsv header mismatch")
        for line in fh:
            day, key, size, etag, lm = line.rstrip("\n").split("\t")
            rows.append({"day": day, "key": key, "size": int(size), "etag": etag})
    return rows


def sample_rel(sid: str, day: str) -> str:
    return f"samples/{DATASET_ID}/{sid}/{day[:4]}/sofie_l2_{day}_{sid}.bin"


def cmd_build(recipe_dir: Path, data_root: Path) -> None:
    rows = read_sources(recipe_dir)
    dl = data_root / "downloads" / DATASET_ID / "days"
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    index = []
    skipped = []
    per_series = {sid: {"samples": 0, "values": 0, "fill": 0, "floor": 0, "six": 0, "f32": 0}
                  for sid in SERIES}
    for i, r in enumerate(rows, 1):
        path = dl / os.path.basename(r["key"])
        if not path.is_file() or path.stat().st_size != r["size"]:
            fail(f"missing or wrong-size local file {path} (run download.sh)")
        try:
            nc = open_day(str(path), r["day"])
        except nc3.NC3Error as exc:
            fail(f"{path}: {exc}")
        for sid, (var, units, lo, hi) in SERIES.items():
            be = read_series(nc, str(path), var)
            try:
                st = series_stats(be, lo, hi, var)
            except nc3.NC3Error as exc:
                fail(f"{path}: {exc}")
            vals = st["vals"]
            n = len(vals)
            if st["fill"] >= FILL_SKIP_SHARE * n:
                skipped.append({"day": r["day"], "series_id": sid, "reason": "fill_share_ge_0.80",
                                "fill": st["fill"], "values": n})
                continue
            le = struct.pack(f"<{n}d", *vals)
            rel = sample_rel(sid, r["day"])
            out = data_root / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".bin.tmp")
            tmp.write_bytes(le)
            os.replace(tmp, out)
            index.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": len(le), "value_count": n,
                "float_format": "ieee754",
                "source_key": r["key"], "source_variable": var, "day": r["day"],
                "events": nc.numrecs, "altitudes": N_ALT,
                "fill_value": FILL, "fill_count": st["fill"], "floor_1e-14_count": st["floor"],
                "six_sig_digit_values": st["six"], "float32_exact_values": st["f32"],
                "min": min(vals), "max": max(vals),
                "sha256": hashlib.sha256(le).hexdigest(),
            })
            ps = per_series[sid]
            ps["samples"] += 1
            ps["values"] += n
            ps["fill"] += st["fill"]
            ps["floor"] += st["floor"]
            ps["six"] += st["six"]
            ps["f32"] += st["f32"]
        if i % 25 == 0 or i == len(rows):
            print(f"[{i}/{len(rows)}] {r['day']} events={nc.numrecs}", flush=True)
    tmp = index_dir / "samples.jsonl.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")
    stats = {"days": len(rows), "skipped": skipped, "series": per_series,
             "total_samples": len(index), "total_bytes": sum(x["sample_size_bytes"] for x in index)}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    for sid, ps in per_series.items():
        share = ps["fill"] / ps["values"] if ps["values"] else 0
        print(f"{sid}: {ps['samples']} samples, {ps['values']} values, {ps['values'] * 8} bytes, "
              f"fill share {share:.3f}, 1e-14 floor {ps['floor']}, "
              f"non-fill 6-sig-digit {ps['six']}/{ps['values'] - ps['fill']}, float32-exact {ps['f32']}")
    print(f"skipped (day, series): {len(skipped)}; total samples {len(index)}, bytes {stats['total_bytes']}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-license").add_argument("html")
    e = sub.add_parser("etag")
    e.add_argument("file")
    e.add_argument("etag")
    v = sub.add_parser("validate")
    v.add_argument("--file", required=True)
    v.add_argument("--day", required=True)
    b = sub.add_parser("build")
    b.add_argument("--recipe-dir", required=True)
    b.add_argument("--data-root", required=True)
    a = ap.parse_args()
    if a.cmd == "check-license":
        cmd_check_license(Path(a.html))
    elif a.cmd == "etag":
        return cmd_etag(a.file, a.etag)
    elif a.cmd == "validate":
        cmd_validate(a.file, a.day)
    elif a.cmd == "build":
        cmd_build(Path(a.recipe_dir), Path(a.data_root))
    return 0


if __name__ == "__main__":
    sys.exit(main())
