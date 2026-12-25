"""Independently re-derive and check the TUM VI imu-static samples.

usage: verify.py <data_root> <recipe_dir>

Independent of build.py's array slicing: the prefix rows are decoded with
struct.iter_unpack('<8d'), each emitted column is re-packed with
struct.pack('<Nd') and compared chunk by chunk with the sample bytes. Also
checked: exact prefix size and header; the full-prefix sha256 when pinned;
the exact index rows (fields, sizes, counts, sha256, stored-dtype min/max,
distinct counts, float32-exact share); manifest sample_count and
total_size_bytes; the same missing-value policy as build (non-finite values,
off-lattice values and non-increasing timestamps are fatal); and
non-degeneracy (>= 1,000 values, >= 20 distinct values, not constant,
float32-exact share <= 0.10, lattice index spread >= 10 steps).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imu_common as C  # noqa: E402

# Independent step expressions (same quantities as imu_common, other formulas).
INV_STEP = {
    "gyro_x": 32768.0 * 180.0 / (500.0 * math.pi),   # LSB per rad/s
    "accel_z": 8192.0 / 9.81,                        # LSB per m/s^2
}


def fail(msg: str) -> None:
    raise C.ValidationError(msg)


def main() -> int:
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    manifest = tomllib.loads(open(os.path.join(recipe_dir, "manifest.toml"), encoding="utf-8").read())
    if manifest["dataset_id"] != C.DATASET_ID:
        fail("manifest dataset_id mismatch")
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != {sid for sid, *_ in C.SERIES}:
        fail(f"manifest series {sorted(mseries)} != recipe series")

    src = os.path.join(data_root, "downloads", C.DATASET_ID, C.PREFIX_NAME)
    if os.path.getsize(src) != C.PREFIX_BYTES:
        fail(f"prefix size {os.path.getsize(src)} != {C.PREFIX_BYTES}")
    with open(src, "rb") as fh:
        head = fh.read(C.HEADER_LEN)
    if head != C.HEADER:
        fail("prefix header differs from pin")
    if C.PREFIX_SHA256:
        h = hashlib.sha256()
        with open(src, "rb") as fh:
            for b in iter(lambda: fh.read(1 << 24), b""):
                h.update(b)
        if h.hexdigest() != C.PREFIX_SHA256:
            fail("prefix sha256 differs from pin")
        print("prefix sha256 pin OK")

    index_path = os.path.join(data_root, "index", C.DATASET_ID, "samples.jsonl")
    rows = [json.loads(line) for line in open(index_path, encoding="utf-8") if line.strip()]
    if [r["series_id"] for r in rows] != [sid for sid, *_ in C.SERIES]:
        fail(f"index series order {[r['series_id'] for r in rows]}")
    by_sid = {r["series_id"]: r for r in rows}

    # the sample directories must hold exactly the one indexed file
    for sid, col, role, step in C.SERIES:
        d = os.path.join(data_root, mseries[sid]["output_path"])
        files = sorted(os.listdir(d))
        if files != [C.SAMPLE_NAME]:
            fail(f"{sid}: sample directory holds {files}")
        if by_sid[sid]["sample_path"] != os.path.join(mseries[sid]["output_path"].rstrip("/"), C.SAMPLE_NAME):
            fail(f"{sid}: index sample_path {by_sid[sid]['sample_path']}")

    fhs = {sid: open(os.path.join(data_root, by_sid[sid]["sample_path"]), "rb") for sid, *_ in C.SERIES}
    acc = {sid: {"sha": hashlib.sha256(), "n": 0, "min": math.inf, "max": -math.inf,
                 "distinct": set(), "f32": 0} for sid, *_ in C.SERIES}
    isfinite = math.isfinite
    prev_t = -math.inf
    chunk = 50_000
    with open(src, "rb") as fh:
        fh.seek(C.HEADER_LEN)
        done = 0
        while done < C.PREFIX_ROWS:
            n = min(chunk, C.PREFIX_ROWS - done)
            buf = fh.read(n * C.ROW_BYTES)
            if len(buf) != n * C.ROW_BYTES:
                fail(f"short prefix read at row {done}")
            tuples = list(struct.iter_unpack("<8d", buf))
            for sid, col, role, step in C.SERIES:
                vals = [t[col] for t in tuples]
                a = acc[sid]
                if step is None:
                    for i, x in enumerate(vals):
                        if not (isfinite(x) and x > prev_t):
                            fail(f"timestamp not finite/increasing at row {done + i}")
                        prev_t = x
                else:
                    inv = INV_STEP[sid]
                    for i, x in enumerate(vals):
                        if not isfinite(x):
                            fail(f"{sid}: non-finite at row {done + i}")
                        q = x * inv
                        if abs(q - round(q)) >= 1e-8 or abs(q) > 32768.5:
                            fail(f"{sid}: off-lattice value {x!r} at row {done + i}")
                    a["distinct"].update(vals)
                    a["f32"] += sum(1 for x in vals if struct.unpack("<f", struct.pack("<f", x))[0] == x)
                expect = struct.pack(f"<{n}d", *vals)
                got = fhs[sid].read(len(expect))
                if got != expect:
                    fail(f"{sid}: sample bytes differ from source column {col} in rows {done}..{done + n - 1}")
                a["sha"].update(got)
                a["n"] += n
                a["min"] = min(a["min"], min(vals))
                a["max"] = max(a["max"], max(vals))
            done += n
    for sid, f in fhs.items():
        if f.read(1):
            fail(f"{sid}: sample has trailing bytes")
        f.close()

    totals = {}
    for sid, col, role, step in C.SERIES:
        r, a, m = by_sid[sid], acc[sid], mseries[sid]
        expect = {
            "dataset_id": C.DATASET_ID, "role": role, "numeric_kind": "float", "bit_width": 64,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": 8 * a["n"], "value_count": a["n"], "sha256": a["sha"].hexdigest(),
            "min": a["min"], "max": a["max"], "source_column": col, "source_file": C.SOURCE_NAME,
        }
        for k, v in expect.items():
            if r.get(k) != v:
                fail(f"{sid}: index {k}={r.get(k)!r}, expected {v!r}")
        if a["n"] != C.PREFIX_ROWS:
            fail(f"{sid}: {a['n']} values")
        if m.get("role") != role or m.get("numeric_kind") != "float" or m.get("bit_width") != 64:
            fail(f"{sid}: manifest role/kind/width mismatch")
        if m.get("sample_count") != 1 or m.get("total_size_bytes") != 8 * a["n"]:
            fail(f"{sid}: manifest sample_count/total_size_bytes {m.get('sample_count')}/{m.get('total_size_bytes')}"
                 f" != 1/{8 * a['n']}")
        if not a["max"] > a["min"]:
            fail(f"{sid}: constant series")
        if step is not None:
            nd = len(a["distinct"])
            share = round(a["f32"] / a["n"], 6)
            if r.get("distinct_values") != nd or r.get("float32_exact_share") != share:
                fail(f"{sid}: index distinct/f32 share {r.get('distinct_values')}/{r.get('float32_exact_share')}"
                     f" != {nd}/{share}")
            if nd < 20:
                fail(f"{sid}: only {nd} distinct values")
            if share > 0.10:
                fail(f"{sid}: float32-exact share {share} > 0.10 (width not honest)")
            spread = round(a["max"] * INV_STEP[sid]) - round(a["min"] * INV_STEP[sid])
            if spread < 10:
                fail(f"{sid}: lattice spread {spread} steps")
            print(f"{sid}: OK {a['n']} values, distinct {nd}, f32-exact {share}, k spread {spread},"
                  f" min {a['min']!r}, max {a['max']!r}")
        else:
            print(f"{sid}: OK {a['n']} timestamps, {a['min']!r} .. {a['max']!r} s")
        totals[role] = totals.get(role, 0) + 8 * a["n"]
    print(f"verify OK: primary bytes {totals.get('primary', 0)}, auxiliary bytes {totals.get('auxiliary', 0)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (C.ValidationError, OSError, KeyError) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
