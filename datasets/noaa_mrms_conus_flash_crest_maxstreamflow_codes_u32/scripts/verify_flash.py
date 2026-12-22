#!/usr/bin/env python3
"""Independent verifier for noaa_mrms_conus_flash_crest_maxstreamflow_codes_u32.

Does not import the build module: it has its own GRIB2 section walker and a naive per-byte
PNG unfilter (filters 0-4, bpp 3), re-derives each field from the downloaded .grib2.gz object
and compares it byte-for-byte with the emitted sample.

Usage: verify_flash.py <data_root> <manifest.toml> <plan.tsv>
"""
from __future__ import annotations

import gzip
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "noaa_mrms_conus_flash_crest_maxstreamflow_codes_u32"
SERIES = "flash_crest_maxstreamflow_codes_u32"
W, H = 7000, 3500
N = W * H
EXPECTED_SAMPLES = 9
FILL, ZERO = 0, 999900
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
    order = []
    p = 16
    while p < len(buf) - 4:
        n = int.from_bytes(buf[p:p + 4], "big")
        secs[buf[p + 4]] = buf[p:p + n]
        order.append(buf[p + 4])
        p += n
    if p != len(buf) - 4 or order != [1, 3, 4, 5, 6, 7]:
        fail(f"section layout {order}")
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
        "la2": sm(int.from_bytes(s3[55:59], "big"), 32),
        "lo2": sm(int.from_bytes(s3[59:63], "big"), 32),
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
    want = {"centre": 161, "npts": N, "gdt": 0, "ni": W, "nj": H, "scan": 0, "pdt": 0, "cat": 12, "num": 1,
            "npts5": N, "drt": 41, "R": -999900.0, "E": 0, "D": 2, "nbits": 24, "bitmap": 255}
    for k, v in want.items():
        if out[k] != v:
            fail(f"GRIB2 {k}={out[k]!r} expected {v!r}")
    # corners in micro-degrees, 10 micro-degree tolerance
    for k, v in (("la1", 54995000), ("lo1", 230005000), ("la2", 20005000), ("lo2", 299995000)):
        if abs(out[k] - v) > 10:
            fail(f"grid corner {k}={out[k]} expected ~{v}")
    return out


def png_decode_naive(png: bytes) -> bytes:
    """Returns little-endian uint32 bytes of the 24-bit big-endian RGB pixel codes."""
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
    if p != len(png) or ihdr != struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0):
        fail("PNG IHDR / trailing bytes")
    raw = zlib.decompress(bytes(idat))
    B = 3
    L = B * W
    if len(raw) != H * (L + 1):
        fail("PNG inflated size")
    out = bytearray(H * L)
    prev = bytearray(L)
    for r in range(H):
        ft = raw[r * (L + 1)]
        cur = bytearray(raw[r * (L + 1) + 1:(r + 1) * (L + 1)])
        if ft == 1:
            for i in range(B, L):
                cur[i] = (cur[i] + cur[i - B]) & 255
        elif ft == 2:
            for i in range(L):
                cur[i] = (cur[i] + prev[i]) & 255
        elif ft == 3:
            for i in range(L):
                a = cur[i - B] if i >= B else 0
                cur[i] = (cur[i] + ((a + prev[i]) >> 1)) & 255
        elif ft == 4:
            for i in range(L):
                a = cur[i - B] if i >= B else 0
                c = prev[i - B] if i >= B else 0
                b = prev[i]
                pp = a + b - c
                pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                cur[i] = (cur[i] + (a if pa <= pb and pa <= pc else (b if pb <= pc else c))) & 255
        elif ft != 0:
            fail(f"PNG filter {ft}")
        out[r * L:(r + 1) * L] = cur
        prev = cur
    # pixel (R,G,B) = code bytes (most significant first) -> little-endian uint32 lanes
    le = bytearray(4 * N)
    le[0::4] = out[2::3]
    le[1::4] = out[1::3]
    le[2::4] = out[0::3]
    return bytes(le)


def selftest() -> None:
    """Round-trip the naive decoder on a tiny synthetic RGB PNG using every filter type."""
    global W, H, N
    saved = (W, H, N)
    W, H = 5, 6
    N = W * H
    vals = [0, 999900, 999910, 3838770, 16777215, 12345678] * 5
    rows = [b"".join(v.to_bytes(3, "big") for v in vals[r * W:(r + 1) * W]) for r in range(H)]
    raw = bytearray()
    prev = bytes(3 * W)
    for r, ft in enumerate([0, 1, 2, 3, 4, 4]):
        cur = rows[r]
        raw.append(ft)
        for i in range(len(cur)):
            a = cur[i - 3] if i >= 3 else 0
            b = prev[i]
            c = prev[i - 3] if i >= 3 else 0
            pr = [0, a, b, (a + b) >> 1,
                  (a if abs(b - c) <= abs(a - c) and abs(b - c) <= abs(a + b - 2 * c)
                   else (b if abs(a - c) <= abs(a + b - 2 * c) else c))][ft]
            raw.append((cur[i] - pr) & 255)
        prev = cur

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))
    got = array("I")
    got.frombytes(png_decode_naive(png))
    if sys.byteorder != "little":
        got.byteswap()
    if list(got) != vals:
        fail("verifier self-test: naive RGB PNG decoder mismatch")
    W, H, N = saved
    print("verifier self-test OK", flush=True)


def main() -> None:
    selftest()
    data_root, manifest_path, plan_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    manifest = tomllib.loads(manifest_path.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ms = series[0]
    if ms.get("role") != "primary" or ms["numeric_kind"] != "uint" or ms["bit_width"] != 32 or ms["endianness"] != "little":
        fail("manifest series type")

    plan = []
    with open(plan_path) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        for line in f:
            if line.strip():
                plan.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    if len(plan) != EXPECTED_SAMPLES:
        fail(f"plan has {len(plan)} rows")
    if len({p["key"] for p in plan}) != len(plan):
        fail("duplicate keys in plan")

    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    if len(rows) != EXPECTED_SAMPLES:
        fail(f"index has {len(rows)} rows, expected {EXPECTED_SAMPLES}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    by_key = {r.get("source_key"): r for r in rows}

    total = 0
    hashes = set()
    fill_masks = []
    probe_positions = range(0, N, 499)
    for p in plan:
        key = p["key"]
        ts = key.rsplit("_", 1)[-1].split(".grib2")[0]
        if ts[9:] != "120000":
            fail(f"{key}: not the 12:00:00 UTC issuance (time rule)")
        r = by_key.get(key)
        if r is None:
            fail(f"no index row for {key}")
        for k in REQUIRED_INDEX:
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["value_count"], r["sample_size_bytes"]) != (
                DATASET_ID, SERIES, "uint", 32, "little", 4, N, 4 * N):
            fail(f"index row fields for {key}")
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES}/{ts}.bin":
            fail(f"sample path {r['sample_path']}")
        obj = data_root / "downloads" / DATASET_ID / "objects" / key.rsplit("/", 1)[-1]
        blob = obj.read_bytes()
        if len(blob) != int(p["size"]) or hashlib.md5(blob).hexdigest() != p["md5"]:
            fail(f"object size/md5 mismatch {obj}")
        if hashlib.sha256(blob).hexdigest() != r.get("source_sha256"):
            fail(f"source sha256 in index does not match {obj}")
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

        vals = array("I")
        vals.frombytes(sample)
        if sys.byteorder != "little":
            vals.byteswap()
        c = Counter(vals)
        f_fill = c.get(FILL, 0) / N
        f_zero = c.get(ZERO, 0) / N
        flowing = sum(v for k, v in c.items() if k > ZERO)
        negative = sum(v for k, v in c.items() if FILL < k < ZERO)
        not10 = sum(v for k, v in c.items() if k % 10)
        top_frac = c.most_common(1)[0][1] / N
        cmax = max(c)
        if len(c) < 2000:
            fail(f"{ts}: only {len(c)} distinct codes (degenerate)")
        if negative:
            fail(f"{ts}: {negative} codes in (0, 999900), i.e. negative flows - semantics violated")
        if not (0.55 <= f_fill <= 0.72):
            fail(f"{ts}: fill (outside-domain) fraction {f_fill:.4f} outside [0.55, 0.72]")
        if flowing < 1_000_000:
            fail(f"{ts}: only {flowing} flowing cells")
        if top_frac >= 0.80:
            fail(f"{ts}: single code fraction {top_frac:.3f} >= 0.80")
        if cmax >= (1 << 24) - 1:
            fail(f"{ts}: code {cmax} saturates the 24-bit packing")
        if cmax < (1 << 20):
            fail(f"{ts}: max code {cmax} < 2^20 - codes do not use the upper bits, check decoding")
        for k, v in (("distinct_codes", len(c)), ("code_max", cmax), ("flowing_cells", flowing),
                     ("codes_not_multiple_of_10", not10)):
            if r.get(k) != v:
                fail(f"{ts}: index {k}={r.get(k)} but recomputed {v}")
        fill_masks.append(bytes(1 if vals[i] == FILL else 0 for i in probe_positions))
        print(f"ok {ts} {p['label']} distinct={len(c)} max={cmax} ({(cmax - ZERO) / 100:.1f} m3/s) "
              f"fill={f_fill:.4f} zero={f_zero:.4f} flowing={flowing} not_mult10={not10} top_frac={top_frac:.4f}",
              flush=True)

    # The fill (code 0) mask is the static FLASH model-domain footprint: it must agree (almost)
    # everywhere across fields, so all samples share one domain.
    ref = fill_masks[0]
    for i, m in enumerate(fill_masks[1:], 1):
        agree = sum(a == b for a, b in zip(ref, m)) / len(ref)
        if agree < 0.995:
            fail(f"fill mask of sample {i} agrees only {agree:.4f} with sample 0")

    expected_files = sorted(f"{p['key'].rsplit('_', 1)[-1].split('.grib2')[0]}.bin" for p in plan)
    if on_disk != expected_files:
        fail(f"sample directory contents {on_disk} != plan")
    if ms["sample_count"] != len(rows):
        fail(f"manifest sample_count {ms['sample_count']} != realized {len(rows)}")
    if ms["total_size_bytes"] != total:
        fail(f"manifest total_size_bytes {ms['total_size_bytes']} != realized {total}")
    if total > 1_000_000_000:
        fail("primary bytes exceed 1 GB cap")
    print(f"verify OK: samples={len(rows)} total_bytes={total}")


if __name__ == "__main__":
    main()
