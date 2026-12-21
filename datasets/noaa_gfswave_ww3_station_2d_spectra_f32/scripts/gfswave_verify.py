#!/usr/bin/env python3
"""Independently re-derive and check every GFS-Wave E(f,theta) float32 sample.

Independent of gfswave_build.py: walks each .spec file as bytes with a cursor
and decodes the WW3 fixed-width value records (7 fields of 11 characters per
line, 1800 values = 257 full lines + one 1-field line) by slicing, not by
whitespace tokenization. Checks the pinned 985-byte header digest, hourly time
lines from the cycle time, the station name, every field shape, byte equality
with the stored sample, 3-significant-digit round trip of every stored float32,
degeneracy, index fields, and manifest totals.
"""
import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "noaa_gfswave_ww3_station_2d_spectra_f32"
SERIES_ID = "gfswave_station_spectrum_efth_f32"
HEADER_LEN = 985
HEADER_SHA256 = "fec718980cfcd0e2b106f566fa975a7dae50f5f97bb99af5ce6344c0befcf40f"
NF, NTH, NT = 50, 36, 385
NVAL = NF * NTH
FIELD = 11
PER_LINE = 7
SIZE = 7753730
DIGITS = set(b"0123456789")


def fail(msg):
    raise SystemExit(f"FATAL: {msg}")


def field_ok(f):
    # b"  0.ddddE+xx" pattern: two blanks, digit, '.', 3 digits, 'E', sign, 2 digits
    return (len(f) == FIELD and f[0:2] == b"  " and f[2] in DIGITS and f[3:4] == b"."
            and all(c in DIGITS for c in f[4:7]) and f[7:8] == b"E" and f[8:9] in (b"+", b"-")
            and f[9] in DIGITS and f[10] in DIGITS)


def decode_file(blob, date, cycle, station):
    if len(blob) != SIZE:
        fail("size")
    if hashlib.sha256(blob[:HEADER_LEN]).hexdigest() != HEADER_SHA256:
        fail("header digest")
    cur = HEADER_LEN
    t0 = dt.datetime(int(date[:4]), int(date[4:6]), int(date[6:8]), int(cycle))
    stq = ("'%-10s'" % station).encode()
    fields = []
    for b in range(NT):
        want = (t0 + dt.timedelta(hours=b)).strftime("%Y%m%d %H%M%S").encode() + b"\n"
        if blob[cur:cur + 16] != want:
            fail(f"block {b}: time line {blob[cur:cur + 16]!r} != {want!r}")
        cur += 16
        nl = blob.index(b"\n", cur)
        if blob[cur:cur + 12] != stq:
            fail(f"block {b}: station {blob[cur:cur + 12]!r}")
        cur = nl + 1  # station line skipped whole
        remaining = NVAL
        while remaining:
            k = min(PER_LINE, remaining)
            line = blob[cur:cur + k * FIELD]
            if blob[cur + k * FIELD:cur + k * FIELD + 1] != b"\n":
                fail(f"block {b}: value line at byte {cur} is not {k} fields")
            for j in range(k):
                f = line[j * FIELD:(j + 1) * FIELD]
                if not field_ok(f):
                    fail(f"block {b}: bad field {f!r}")
                fields.append(f)
            cur += k * FIELD + 1
            remaining -= k
    if cur != len(blob):
        fail(f"{len(blob) - cur} trailing bytes after {NT} blocks")
    return fields


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--pinned", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()

    with open(a.pinned, encoding="utf-8") as fh:
        lines = [l.rstrip("\n").split("\t") for l in fh if l.strip()]
    hdr, pinned = lines[0], [dict(zip(lines[0], l)) for l in lines[1:]]
    with open(os.path.join(a.downloads, "SHA256SUMS"), encoding="utf-8") as fh:
        sums = dict(reversed(l.rstrip("\n").split("  ", 1)) for l in fh if l.strip())

    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        index = {json.loads(l)["sample_path"]: json.loads(l) for l in fh if l.strip()}

    seen = set()
    n_vals = n_bytes = 0
    for r in pinned:
        date, cycle, station = r["date"], r["cycle"], r["station"]
        src = f"gfswave.{date}_{cycle}z.{station}.spec"
        with open(os.path.join(a.downloads, src), "rb") as fh:
            blob = fh.read()
        if hashlib.md5(blob).hexdigest() != r["md5_etag"]:
            fail(f"{src}: md5")
        sha = hashlib.sha256(blob).hexdigest()
        if sums.get(src) != sha:
            fail(f"{src}: sha256 vs SHA256SUMS")
        fields = decode_file(blob, date, cycle, station)
        vals = [float(f) for f in fields]
        expected = struct.pack("<%df" % len(vals), *vals)
        stored32 = struct.unpack("<%df" % len(vals), expected)
        cnt = collections.Counter(stored32)
        top_share = cnt.most_common(1)[0][1] / len(stored32)
        degenerate = all(v == 0.0 for v in stored32) or len(cnt) < 1000 or top_share >= 0.80
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{date}_{cycle}z_{station}.f32"
        if degenerate:
            if rel in index:
                fail(f"{rel}: degenerate sample was emitted")
            print(f"excluded-degenerate {src}")
            continue
        if rel not in index:
            fail(f"{rel}: missing from index")
        with open(os.path.join(a.data_root, rel), "rb") as fh:
            got = fh.read()
        if got != expected:
            fail(f"{rel}: bytes differ from independent re-parse")
        # 3-significant-digit round trip of every stored float32 value
        for f, x in zip(fields, stored32):
            mant = f[4:7].decode()
            exp = int(f[8:11].decode())
            if mant == "000":
                if x != 0.0:
                    fail(f"{rel}: zero token stored as {x!r}")
                continue
            if mant[0] == "0":
                fail(f"{rel}: non-normalized token {f!r}")
            want = f"{mant[0]}.{mant[1:]}e{exp - 1:+03d}"
            if "%.2e" % x != want:
                fail(f"{rel}: float32 {x!r} does not round-trip token {f!r}")
        row = index[rel]
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 32, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(expected),
            "value_count": NT * NVAL, "source_sha256": sha,
            "min": min(stored32), "max": max(stored32),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
        if len(expected) != NT * NVAL * 4:
            fail(f"{rel}: size")
        seen.add(rel)
        n_vals += len(stored32)
        n_bytes += len(expected)
        print(f"ok {rel} distinct={len(cnt)} top_share={top_share:.4f}")

    if set(index) != seen:
        fail(f"index has unexpected rows: {sorted(set(index) - seen)}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{f}" for f in os.listdir(os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID))}
    if on_disk != seen:
        fail(f"sample directory mismatch: extra={sorted(on_disk - seen)} missing={sorted(seen - on_disk)}")

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series")
    if prim[0]["sample_count"] != len(seen) or prim[0]["total_size_bytes"] != n_bytes:
        fail(f"manifest totals sample_count={prim[0]['sample_count']} total_size_bytes={prim[0]['total_size_bytes']} "
             f"but realized {len(seen)} / {n_bytes}")
    if len(seen) < 20:
        fail("fewer than 20 samples")
    print(f"verify ok samples={len(seen)} values={n_vals} bytes={n_bytes}")


if __name__ == "__main__":
    sys.exit(main())
