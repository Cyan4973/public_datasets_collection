#!/usr/bin/env python3
"""Independent verifier for noaa_mrms_conus_precipflag_codes_u8.

Does not import the build module: it has its own GRIB2 section walker and a naive
per-byte PNG unfilter (filters 0-4, bpp 1), re-derives each field from the downloaded
.grib2.gz object and compares it byte-for-byte with the emitted sample.

Usage: verify_precipflag.py <data_root> <manifest.toml> <plan.tsv>
       verify_precipflag.py decode <file.grib2.gz> <out.bin>   (re-derive one object; cross-check aid)
"""
from __future__ import annotations

import gzip
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from collections import Counter
from pathlib import Path

DATASET_ID = "noaa_mrms_conus_precipflag_codes_u8"
SERIES = "precipflag_codes_u8"
W, H = 7000, 3500
N = W * H
EXPECTED_SAMPLES = 40
# NSSL MRMS flag table, stored code X = flag + 3 (R = -3, E = 0, D = 0).
DOCUMENTED = {0: "no coverage (-3)", 2: "missing (-1)", 3: "no precipitation (0)", 4: "warm stratiform rain (1)",
              6: "snow (3)", 9: "convection (6)", 10: "hail (7)", 13: "cool stratiform rain (10)",
              94: "tropical stratiform rain (91)", 99: "tropical convective rain (96)"}
BACKGROUND = (0, 2, 3)
REQUIRED_INDEX = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", flush=True)
    sys.exit(1)


def sm(v: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return -(v & (sign - 1)) if v & sign else v


def walk(buf: bytes) -> dict:
    if buf[:4] != b"GRIB" or buf[7] != 2 or buf[6] != 209:
        fail("indicator section")
    if int.from_bytes(buf[8:16], "big") != len(buf) or buf[-4:] != b"7777":
        fail("message length / end marker")
    secs = {}
    p = 16
    while p < len(buf) - 4:
        n = int.from_bytes(buf[p:p + 4], "big")
        if buf[p + 4] in secs:
            fail(f"repeated section {buf[p + 4]}")
        secs[buf[p + 4]] = buf[p:p + n]
        p += n
    if p != len(buf) - 4 or sorted(secs) != [1, 3, 4, 5, 6, 7]:
        fail(f"section layout {sorted(secs)}")
    s1, s3, s4, s5, s6, s7 = (secs[i] for i in (1, 3, 4, 5, 6, 7))
    out = {
        "centre": int.from_bytes(s1[5:7], "big"),
        "time": "%04d%02d%02d-%02d%02d%02d" % ((int.from_bytes(s1[12:14], "big"),) + tuple(s1[14:19])),
        "npts": int.from_bytes(s3[6:10], "big"),
        "gdt": int.from_bytes(s3[12:14], "big"),
        "ni": int.from_bytes(s3[30:34], "big"),
        "nj": int.from_bytes(s3[34:38], "big"),
        "la1": sm(int.from_bytes(s3[46:50], "big"), 32),
        "lo1": sm(int.from_bytes(s3[50:54], "big"), 32),
        "scan": s3[71],
        "pdt": int.from_bytes(s4[7:9], "big"),
        "cat": s4[9],
        "num": s4[10],
        "npts5": int.from_bytes(s5[5:9], "big"),
        "drt": int.from_bytes(s5[9:11], "big"),
        "R": struct.unpack(">f", s5[11:15])[0],
        "E": sm(int.from_bytes(s5[15:17], "big"), 16),
        "D": sm(int.from_bytes(s5[17:19], "big"), 16),
        "nbits": s5[19],
        "bitmap": s6[5],
        "png": s7[5:],
    }
    want = {"centre": 161, "npts": N, "gdt": 0, "ni": W, "nj": H, "la1": 54995000, "lo1": 230005000, "scan": 0,
            "pdt": 0, "cat": 6, "num": 0, "npts5": N, "drt": 41, "R": -3.0, "E": 0, "D": 0, "nbits": 8,
            "bitmap": 255}
    for k, v in want.items():
        if out[k] != v:
            fail(f"GRIB2 {k}={out[k]!r} expected {v!r}")
    return out


def png_decode_naive(png: bytes) -> bytes:
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        fail("PNG signature")
    p = 8
    idat = bytearray()
    ihdr = None
    while True:
        n = int.from_bytes(png[p:p + 4], "big")
        t = png[p + 4:p + 8]
        d = png[p + 8:p + 8 + n]
        if zlib.crc32(t + d) != int.from_bytes(png[p + 8 + n:p + 12 + n], "big"):
            fail("PNG chunk CRC")
        p += 12 + n
        if t == b"IHDR":
            ihdr = d
        elif t == b"IDAT":
            idat += d
        elif t == b"IEND":
            break
    if p != len(png) or ihdr != struct.pack(">IIBBBBB", W, H, 8, 0, 0, 0, 0):
        fail("PNG IHDR / trailing bytes")
    raw = zlib.decompress(bytes(idat))
    L = W
    if len(raw) != H * (L + 1):
        fail("PNG inflated size")
    out = bytearray(H * L)
    prev = bytearray(L)
    for r in range(H):
        ft = raw[r * (L + 1)]
        cur = bytearray(raw[r * (L + 1) + 1:(r + 1) * (L + 1)])
        if ft == 1:
            for i in range(1, L):
                cur[i] = (cur[i] + cur[i - 1]) & 255
        elif ft == 2:
            for i in range(L):
                cur[i] = (cur[i] + prev[i]) & 255
        elif ft == 3:
            for i in range(L):
                a = cur[i - 1] if i >= 1 else 0
                cur[i] = (cur[i] + ((a + prev[i]) >> 1)) & 255
        elif ft == 4:
            for i in range(L):
                a = cur[i - 1] if i >= 1 else 0
                c = prev[i - 1] if i >= 1 else 0
                b = prev[i]
                pp = a + b - c
                pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                cur[i] = (cur[i] + (a if pa <= pb and pa <= pc else (b if pb <= pc else c))) & 255
        elif ft != 0:
            fail(f"PNG filter {ft}")
        out[r * L:(r + 1) * L] = cur
        prev = cur
    return bytes(out)


def main() -> None:
    if len(sys.argv) == 4 and sys.argv[1] == "decode":
        g = walk(gzip.decompress(Path(sys.argv[2]).read_bytes()))
        Path(sys.argv[3]).write_bytes(png_decode_naive(g["png"]))
        print(f"decoded {g['time']}")
        return
    data_root, manifest_path, plan_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    manifest = tomllib.loads(manifest_path.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ms = series[0]
    if ms.get("role") != "primary" or ms["numeric_kind"] != "uint" or ms["bit_width"] != 8 or ms["endianness"] != "little":
        fail("manifest series type")

    plan = []
    with open(plan_path) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        for line in f:
            if line.strip():
                plan.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    if len(plan) != EXPECTED_SAMPLES:
        fail(f"plan has {len(plan)} rows")
    hours = Counter(p["key"].rsplit("-", 1)[-1][:2] for p in plan)
    if len(hours) < 8:
        fail(f"plan covers only hours {sorted(hours)}")

    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    if len(rows) != EXPECTED_SAMPLES:
        fail(f"index has {len(rows)} rows, expected {EXPECTED_SAMPLES}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    by_key = {r.get("source_key"): r for r in rows}

    total = 0
    hashes = set()
    nocov_masks = []
    agg: Counter = Counter()
    probe_positions = range(0, N, 997)
    for p in plan:
        key = p["key"]
        ts = key.rsplit("_", 1)[-1].split(".")[0]
        r = by_key.get(key)
        if r is None:
            fail(f"no index row for {key}")
        for k in REQUIRED_INDEX:
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["value_count"], r["sample_size_bytes"]) != (
                DATASET_ID, SERIES, "uint", 8, "little", 1, N, N):
            fail(f"index row fields for {key}")
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES}/{ts}.bin":
            fail(f"sample path {r['sample_path']}")
        obj = data_root / "downloads" / DATASET_ID / "objects" / key.rsplit("/", 1)[-1]
        blob = obj.read_bytes()
        if len(blob) != int(p["size"]) or hashlib.md5(blob).hexdigest() != p["md5"]:
            fail(f"object size/md5 mismatch {obj}")
        g = walk(gzip.decompress(blob))
        if g["time"] != ts:
            fail(f"reference time {g['time']} != {ts}")
        derived = png_decode_naive(g["png"])
        sample = (data_root / r["sample_path"]).read_bytes()
        if sample != derived:
            fail(f"sample {r['sample_path']} differs from independent re-derivation")
        h = hashlib.sha256(sample).hexdigest()
        if h != r.get("sha256"):
            fail("index sha256")
        if h in hashes:
            fail(f"duplicate sample {r['sample_path']}")
        hashes.add(h)
        total += len(sample)

        c = Counter(sample)
        agg.update(c)
        undocumented = {k: v for k, v in c.items() if k not in DOCUMENTED}
        if undocumented:
            fail(f"{ts}: codes outside the documented NSSL flag table {undocumented} - document them in README/manifest "
                 "and in DOCUMENTED before accepting (never remap)")
        f0 = c.get(0, 0) / N
        f3 = c.get(3, 0) / N
        f2 = c.get(2, 0) / N
        precip = N - sum(c.get(k, 0) for k in BACKGROUND)
        precip_classes = [k for k in c if k not in BACKGROUND]
        top_frac = c.most_common(1)[0][1] / N
        if len(c) < 4 or len(precip_classes) < 2:
            fail(f"{ts}: degenerate field, codes {dict(c)}")
        if not (0.30 <= f0 <= 0.40):
            fail(f"{ts}: no-coverage fraction {f0:.4f} outside [0.30,0.40]")
        if precip < 10000:
            fail(f"{ts}: only {precip} precipitation points")
        if f2 > 0.05:
            fail(f"{ts}: missing (code 2) fraction {f2:.4f} > 0.05")
        if top_frac >= 0.80:
            fail(f"{ts}: single code fraction {top_frac:.3f} >= 0.80")
        if r.get("code_counts") != {str(k): v for k, v in sorted(c.items())}:
            fail(f"{ts}: index code_counts disagree with recomputation")
        if r.get("distinct_codes") != len(c) or r.get("precip_points") != precip:
            fail(f"{ts}: index distinct_codes/precip_points disagree")
        nocov_masks.append(bytes(1 if sample[i] == 0 else 0 for i in probe_positions))
        print(f"ok {ts} {p['label']} codes={dict(sorted(c.items()))} f0={f0:.4f} f3={f3:.4f} "
              f"precip={precip} top_frac={top_frac:.4f}", flush=True)

    # The no-coverage (code 0) mask is a nearly static radar-coverage footprint.
    ref = nocov_masks[0]
    for i, m in enumerate(nocov_masks[1:], 1):
        agree = sum(a == b for a, b in zip(ref, m)) / len(ref)
        if agree < 0.97:
            fail(f"no-coverage mask of sample {i} agrees only {agree:.4f} with sample 0")
    # Season coverage must be real: snow, convection and both tropical classes occur somewhere.
    for k in (4, 6, 9, 13, 94, 99):
        if agg.get(k, 0) < 1000:
            fail(f"class code {k} ({DOCUMENTED[k]}) nearly absent from the whole collection ({agg.get(k, 0)})")

    expected_files = sorted(f"{p['key'].rsplit('_', 1)[-1].split('.')[0]}.bin" for p in plan)
    if on_disk != expected_files:
        fail(f"sample directory contents {on_disk} != plan")
    if ms["sample_count"] != len(rows):
        fail(f"manifest sample_count {ms['sample_count']} != realized {len(rows)}")
    if ms["total_size_bytes"] != total:
        fail(f"manifest total_size_bytes {ms['total_size_bytes']} != realized {total}")
    if total > 1_000_000_000:
        fail("primary bytes exceed 1 GB cap")
    print("aggregate code counts: " + ", ".join(f"{k} {DOCUMENTED[k]}={v}" for k, v in sorted(agg.items())))
    print(f"verify OK: samples={len(rows)} total_bytes={total}")


if __name__ == "__main__":
    main()
