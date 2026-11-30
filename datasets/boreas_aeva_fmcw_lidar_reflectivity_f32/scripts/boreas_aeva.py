#!/usr/bin/env python3
"""Boreas Aeva Aeries II FMCW lidar frame helper (pure standard library).

Boreas `aeva/<timestamp_us>.bin` files of the December 2024 campaign hold N
points x 40 bytes, little-endian: eight float32 fields
  0 x, 1 y, 2 z (m, sensor frame), 3 radial_velocity (m/s), 4 intensity,
  5 signal_quality, 6 reflectivity, 7 time (per-point offset)
followed by one 8-byte point_flags word (stored as float64 per pyboreas; it is
a bit field and is never interpreted here). See pyboreas utils.load_lidar:
"Can also be used to load an Aeva lidar pointcloud using dim=10 (np.ndarray)
(N, 10) from path [x, y, z, radial velocity, intensity, signal quality,
reflectivity, time, point_flags] (where pointflags is a float64, so counts as
two fields if you're loading 10 fields as float32)".

Subcommands
  self-test        exercise the parser/validator on synthetic frames
  parse-listing    parse one S3 ListObjectsV2 XML page, append rows, print the
                   URL-encoded continuation token (empty when done)
  select           pick evenly spaced frames per sequence from listing TSVs
  check-payloads   validate downloaded frames against sources.tsv
  check-file       validate one downloaded frame (size, MD5, semantics)

Validation policy (shared by download, build and verify; verify re-implements
it independently): the file size must be a positive multiple of 40 with at
least MIN_POINTS points; every one of the eight float32 fields must be finite;
|x|, |y|, |z| <= 1000 m; |radial_velocity| <= 300 m/s; TIME_MIN <= time <=
TIME_MAX; reflectivity >= 0. Any violation is fatal (it would mean a layout
change or corrupt payload); nothing is clamped, dropped or imputed.
Reflectivity 0 is a legitimate value and is kept (counted in diagnostics).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import math
import re
import sys
import urllib.parse
from array import array
from pathlib import Path

POINT_BYTES = 40
FLOATS_PER_POINT = 10          # 8 float32 fields + one 8-byte flags word
REFL_FIELD = 6
MIN_POINTS = 10_000
COORD_MAX = 1000.0
RV_MAX = 300.0
TIME_MIN = 0.0
TIME_MAX = 1.0e9
RETRO_THRESHOLD = 100.0        # diagnostics only
SEQ_RE = re.compile(r"^boreas-2024-12-\d{2}-\d{2}-\d{2}$")   # excludes ...-aeva-lidar-calib
KEY_RE = re.compile(r"^(boreas-\d{4}-\d{2}-\d{2}-\d{2}-\d{2})/aeva/(\d{16})\.bin$")
SOURCES_FIELDS = ["sequence", "timestamp_us", "key", "size_bytes", "md5", "point_count",
                  "sequence_frame_index", "sequence_frame_count"]


def float_array(raw: bytes) -> array:
    values = array("f")
    if values.itemsize != 4:
        raise SystemExit("platform float is not 32-bit")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def decode_frame(raw: bytes, label: str = "frame") -> dict:
    """Validate one frame; return the reflectivity bytes (<f4) plus diagnostics.

    Raises ValueError on any policy violation.
    """
    if len(raw) == 0 or len(raw) % POINT_BYTES != 0:
        raise ValueError(f"{label}: size {len(raw)} is not a positive multiple of {POINT_BYTES}")
    n = len(raw) // POINT_BYTES
    if n < MIN_POINTS:
        raise ValueError(f"{label}: only {n} points (< {MIN_POINTS})")
    values = float_array(raw)
    cols = [values[j::FLOATS_PER_POINT] for j in range(8)]
    names = ["x", "y", "z", "radial_velocity", "intensity", "signal_quality", "reflectivity", "time"]
    for name, col in zip(names, cols):
        # Every field is bounded far below 1e30, so a finite float64 sum proves all finite.
        if not math.isfinite(sum(col)):
            bad = sum(1 for v in col if not math.isfinite(v))
            raise ValueError(f"{label}: {bad} non-finite {name} values")
    for name, col in zip(names[:3], cols[:3]):
        lo, hi = min(col), max(col)
        if lo < -COORD_MAX or hi > COORD_MAX:
            raise ValueError(f"{label}: {name} range [{lo}, {hi}] outside +-{COORD_MAX} m")
    lo, hi = min(cols[3]), max(cols[3])
    if lo < -RV_MAX or hi > RV_MAX:
        raise ValueError(f"{label}: radial_velocity range [{lo}, {hi}] outside +-{RV_MAX}")
    tmin, tmax = min(cols[7]), max(cols[7])
    if tmin < TIME_MIN or tmax > TIME_MAX:
        raise ValueError(f"{label}: time range [{tmin}, {tmax}] outside [{TIME_MIN}, {TIME_MAX}]")
    refl = cols[REFL_FIELD]
    rmin, rmax = min(refl), max(refl)
    if rmin < 0.0:
        raise ValueError(f"{label}: negative reflectivity {rmin}")
    out = array("f", refl)
    if sys.byteorder != "little":
        out.byteswap()
    distinct = len(set(refl))
    return {
        "point_count": n,
        "reflectivity": out.tobytes(),
        "min": float(rmin),
        "max": float(rmax),
        "zero_count": sum(1 for v in refl if v == 0.0),
        "retro_count": sum(1 for v in refl if v > RETRO_THRESHOLD),
        "distinct_values": distinct,
        "time_min": float(tmin),
        "time_max": float(tmax),
    }


def synth_frame(n: int, refl_fn, time_fn=lambda i: 1000.0 * i, x_fn=lambda i: 1.5 + i * 1e-3) -> bytes:
    import struct
    buf = bytearray()
    for i in range(n):
        buf += struct.pack("<8fd", x_fn(i), -2.0, 0.25, (i % 50) / 256.0, -50.0, 12.0,
                           refl_fn(i), time_fn(i), 2.0)
    return bytes(buf)


def cmd_self_test(_args) -> int:
    import struct
    n = MIN_POINTS + 7
    refl = [struct.unpack("<f", struct.pack("<f", 0.3 + (i * 7919 % 10007) * 0.0137))[0] for i in range(n)]
    refl[5] = 0.0
    refl[9] = 24783.7
    refl = [struct.unpack("<f", struct.pack("<f", v))[0] for v in refl]
    raw = synth_frame(n, lambda i: refl[i])
    res = decode_frame(raw, "synthetic")
    assert res["point_count"] == n
    assert res["reflectivity"] == struct.pack(f"<{n}f", *refl)
    # cross-check against an independent struct-based extraction of field 6
    assert res["reflectivity"] == b"".join(raw[40 * i + 24:40 * i + 28] for i in range(n))
    assert res["zero_count"] == 1 and res["max"] == refl[9] and res["min"] == 0.0
    assert res["retro_count"] == sum(1 for v in refl if v > RETRO_THRESHOLD)
    failures = 0
    bad_cases = {
        "truncated": raw[:-5],
        "nan_refl": synth_frame(n, lambda i: float("nan") if i == 3 else 4.0),
        "inf_refl": synth_frame(n, lambda i: float("inf") if i == 3 else 4.0),
        "negative_refl": synth_frame(n, lambda i: -1.0 if i == 2 else 4.0),
        "bad_time": synth_frame(n, lambda i: 4.0, time_fn=lambda i: -5.0 if i == 7 else 1.0),
        "bad_x": synth_frame(n, lambda i: 4.0, x_fn=lambda i: 5000.0 if i == 8 else 1.0),
        "too_few_points": synth_frame(100, lambda i: 4.0),
        "velodyne_layout": raw[: (len(raw) // 24) * 24][:24 * 20000] + b"\0" * 16,
    }
    for name, payload in bad_cases.items():
        try:
            decode_frame(payload, name)
        except ValueError:
            continue
        print(f"self-test: case {name} was not rejected", file=sys.stderr)
        failures += 1
    if failures:
        return 1
    print(f"self-test ok (synthetic frame of {n} points; {len(bad_cases)} invalid cases rejected)")
    return 0


def cmd_parse_listing(args) -> int:
    text = Path(args.xml).read_text(encoding="utf-8")
    if "<ListBucketResult" not in text:
        raise SystemExit(f"{args.xml}: not a ListBucketResult page")
    rows = []
    for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = re.search(r"<Key>([^<]*)</Key>", block).group(1)
        size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
        etag = re.search(r"<ETag>([^<]*)</ETag>", block).group(1).replace("&quot;", "").strip('"')
        rows.append((key, size, etag))
    with open(args.append, "a", encoding="utf-8") as handle:
        for key, size, etag in rows:
            handle.write(f"{key}\t{size}\t{etag}\n")
    truncated = re.search(r"<IsTruncated>(true|false)</IsTruncated>", text).group(1) == "true"
    token = re.search(r"<NextContinuationToken>([^<]*)</NextContinuationToken>", text)
    if truncated:
        if not token:
            raise SystemExit(f"{args.xml}: truncated page without continuation token")
        print(urllib.parse.quote(token.group(1).replace("&amp;", "&"), safe=""))
    else:
        print("")
    return 0


def cmd_select(args) -> int:
    per_seq = args.per_sequence
    out_rows = []
    sequences = []
    for path in sorted(Path(args.listing_dir).glob("*.tsv")):
        seq = path.stem
        if not SEQ_RE.match(seq):
            raise SystemExit(f"unexpected sequence listing {seq}")
        frames = []
        for line in path.read_text(encoding="utf-8").splitlines():
            key, size, etag = line.split("\t")
            m = KEY_RE.match(key)
            if not m or m.group(1) != seq:
                raise SystemExit(f"{seq}: unexpected key {key}")
            if not re.fullmatch(r"[0-9a-f]{32}", etag):
                raise SystemExit(f"{seq}: multipart or odd ETag {etag} for {key}")
            size = int(size)
            if size % POINT_BYTES:
                raise SystemExit(f"{seq}: {key} size {size} not a multiple of {POINT_BYTES}")
            frames.append((m.group(2), key, size, etag))
        frames.sort()
        n = len(frames)
        if n < per_seq * 10:
            raise SystemExit(f"{seq}: only {n} frames")
        sequences.append((seq, n))
        for k in range(per_seq):
            idx = ((2 * k + 1) * n) // (2 * per_seq)
            ts, key, size, etag = frames[idx]
            if size // POINT_BYTES < MIN_POINTS:
                raise SystemExit(f"{seq}: selected frame {key} has only {size // POINT_BYTES} points")
            out_rows.append({
                "sequence": seq, "timestamp_us": ts, "key": key, "size_bytes": size, "md5": etag,
                "point_count": size // POINT_BYTES, "sequence_frame_index": idx,
                "sequence_frame_count": n,
            })
    with open(args.out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SOURCES_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(out_rows)
    total = sum(r["size_bytes"] for r in out_rows)
    print(f"sequences={len(sequences)} selected={len(out_rows)} bytes={total} "
          f"points={sum(r['point_count'] for r in out_rows)}")
    for seq, n in sequences:
        print(f"  {seq} frames={n}")
    return 0


def load_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows or list(rows[0].keys()) != SOURCES_FIELDS:
        raise SystemExit(f"{path}: unexpected header")
    for row in rows:
        for key in ("size_bytes", "point_count", "sequence_frame_index", "sequence_frame_count"):
            row[key] = int(row[key])
        if not SEQ_RE.match(row["sequence"]):
            raise SystemExit(f"{path}: sequence {row['sequence']} outside the December 2024 drive sequences")
        m = KEY_RE.match(row["key"])
        if not m or m.group(1) != row["sequence"] or m.group(2) != row["timestamp_us"]:
            raise SystemExit(f"{path}: inconsistent key {row['key']}")
    return rows


def local_path(download_dir: Path, row: dict) -> Path:
    return download_dir / row["sequence"] / f"{row['timestamp_us']}.bin"


def check_one(path: Path, row: dict, semantic: bool = True) -> str | None:
    if not path.is_file():
        return "missing"
    size = path.stat().st_size
    if size != row["size_bytes"]:
        return f"size {size} != {row['size_bytes']}"
    raw = path.read_bytes()
    md5 = hashlib.md5(raw).hexdigest()
    if md5 != row["md5"]:
        return f"md5 {md5} != {row['md5']}"
    if semantic:
        try:
            decode_frame(raw, row["key"])
        except ValueError as exc:
            return str(exc)
    return None


def cmd_check_file(args) -> int:
    rows = {r["key"]: r for r in load_sources(Path(args.sources))}
    row = rows.get(args.key)
    if row is None:
        raise SystemExit(f"key {args.key} not pinned")
    problem = check_one(Path(args.file), row)
    if problem:
        print(f"INVALID {args.key}: {problem}", file=sys.stderr)
        return 1
    return 0


def cmd_check_payloads(args) -> int:
    rows = load_sources(Path(args.sources))
    download_dir = Path(args.download_dir)
    bad = []
    for row in rows:
        # --list only needs a cheap check: size + MD5 (the semantic check ran at fetch time).
        problem = check_one(local_path(download_dir, row), row, semantic=not args.list)
        if problem:
            bad.append((row, problem))
    if args.list:
        for row, _ in bad:
            print(row["key"])
        return 0
    for row, problem in bad:
        print(f"INVALID {row['key']}: {problem}", file=sys.stderr)
    if bad:
        return 1
    print(f"payloads ok: {len(rows)} frames, {sum(r['size_bytes'] for r in rows)} bytes")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("self-test")
    p = sub.add_parser("parse-listing")
    p.add_argument("--xml", required=True)
    p.add_argument("--append", required=True)
    p = sub.add_parser("select")
    p.add_argument("--listing-dir", required=True)
    p.add_argument("--per-sequence", type=int, default=6)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-payloads")
    p.add_argument("--sources", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--list", action="store_true")
    p = sub.add_parser("check-file")
    p.add_argument("--sources", required=True)
    p.add_argument("--key", required=True)
    p.add_argument("--file", required=True)
    args = parser.parse_args()
    return {
        "self-test": cmd_self_test,
        "parse-listing": cmd_parse_listing,
        "select": cmd_select,
        "check-payloads": cmd_check_payloads,
        "check-file": cmd_check_file,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
