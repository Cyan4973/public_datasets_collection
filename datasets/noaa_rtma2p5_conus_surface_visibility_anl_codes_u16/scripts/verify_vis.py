#!/usr/bin/env python3
"""Independent verifier for noaa_rtma2p5_conus_surface_visibility_anl_codes_u16.

usage: verify_vis.py <data_root> <manifest.toml> <plan.tsv>

Does not import the build parser. For every plan date it re-reads the downloaded GRIB2
message, walks the sections with its own reader, checks the pinned layout, unpacks the
14-bit simple-packing stream with a streaming bit accumulator (a different algorithm
from the build's 7-byte-group unpacker), and requires byte equality with the emitted
sample. It also checks the index rows, the manifest totals, the scope (the 1st and
15th of every month 2024-01..2026-12 or a logged substitution within 3 days), the
value domain (0..15999) and non-degeneracy (no constant field, >= 100 distinct codes,
max >= 256, no single code >= 80% of a field, no duplicate samples).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "noaa_rtma2p5_conus_surface_visibility_anl_codes_u16"
SERIES_ID = "vis_surface_anl_codes_u16"
NX, NY = 2345, 1597
N = NX * NY
WIDTH = 14
CAP = 15999
MSG_LEN = 6553877


def fail(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def walk(buf: bytes) -> dict[int, bytes]:
    if buf[:4] != b"GRIB" or buf[-4:] != b"7777":
        fail("not a single GRIB message")
    if buf[7] != 2 or buf[6] != 0:
        fail(f"edition {buf[7]} discipline {buf[6]}")
    if int.from_bytes(buf[8:16], "big") != len(buf):
        fail("section 0 length mismatch")
    secs: dict[int, bytes] = {}
    i = 16
    while i < len(buf) - 4:
        ln = int.from_bytes(buf[i:i + 4], "big")
        num = buf[i + 4]
        if ln < 5 or i + ln > len(buf) - 4 or num in secs:
            fail(f"bad section {num} at {i}")
        secs[num] = buf[i:i + ln]
        i += ln
    if i != len(buf) - 4 or sorted(secs) != [1, 3, 4, 5, 6, 7]:
        fail(f"sections {sorted(secs)}")
    return secs


def u(b: bytes) -> int:
    return int.from_bytes(b, "big")


def check_layout(s: dict[int, bytes], date: str) -> int:
    s1, s3, s4, s5, s6, s7 = (s[k] for k in (1, 3, 4, 5, 6, 7))
    y, mo, d, h, mi, se = u(s1[12:14]), s1[14], s1[15], s1[16], s1[17], s1[18]
    want = dt.datetime.strptime(date, "%Y%m%d").replace(hour=12)
    if (u(s1[5:7]), s1[11]) != (7, 0) or dt.datetime(y, mo, d, h, mi, se) != want:
        fail(f"{date}: section 1 centre/reference time mismatch")
    checks = {
        "npts": (u(s3[6:10]), N), "gdt": (u(s3[12:14]), 30), "nx": (u(s3[30:34]), NX), "ny": (u(s3[34:38]), NY),
        "la1": (u(s3[38:42]), 19228976), "lo1": (u(s3[42:46]), 233723448), "lov": (u(s3[51:55]), 265000000),
        "dx": (u(s3[55:59]), 2539703), "dy": (u(s3[59:63]), 2539703), "scan": (s3[64], 64),
        "latin1": (u(s3[65:69]), 25000000), "latin2": (u(s3[69:73]), 25000000),
        "pdt": (u(s4[7:9]), 0), "cat": (s4[9], 19), "num": (s4[10], 0), "fcst": (u(s4[18:22]), 0),
        "sfc": (s4[22], 1), "ndata": (u(s5[5:9]), N), "drt": (u(s5[9:11]), 0),
        "R": (struct.unpack(">f", s5[11:15])[0], 1.0), "E": (u(s5[15:17]), 0), "D": (u(s5[17:19]), 0),
        "nbits": (s5[19], WIDTH), "bitmap": (s6[5], 255), "s6len": (len(s6), 6),
        "s7len": (len(s7), 5 + (N * WIDTH + 7) // 8),
    }
    bad = [f"{k}={g!r}!={w!r}" for k, (g, w) in checks.items() if g != w]
    if bad:
        fail(f"{date}: layout {bad}")
    return s3[64]


def unpack_stream(data: bytes, n: int, width: int) -> bytearray:
    """Streaming MSB-first bit reader; returns little-endian uint16 bytes."""
    out = bytearray(2 * n)
    acc = 0
    nacc = 0
    k = 0
    mask = (1 << width) - 1
    for byte in data:
        acc = (acc << 8) | byte
        nacc += 8
        if nacc >= width:
            nacc -= width
            v = (acc >> nacc) & mask
            acc &= (1 << nacc) - 1
            out[2 * k] = v & 0xFF
            out[2 * k + 1] = v >> 8
            k += 1
            if k == n:
                break
    if k != n:
        fail(f"unpacked {k} codes, expected {n}")
    return out


def selftest() -> None:
    import random
    rng = random.Random(7)
    vals = [rng.randrange(1 << WIDTH) for _ in range(1001)]
    bits = "".join(format(v, f"0{WIDTH}b") for v in vals)
    bits += "0" * (-len(bits) % 8)
    data = int(bits, 2).to_bytes(len(bits) // 8, "big")
    got = unpack_stream(data, len(vals), WIDTH)
    if list(struct.unpack(f"<{len(vals)}H", got)) != vals:
        fail("selftest unpack_stream")


def main() -> int:
    data_root, manifest_path, plan_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    selftest()
    manifest = tomllib.loads(manifest_path.read_text())
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id")
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    ser = prim[0]
    if (ser.get("numeric_kind"), ser.get("bit_width"), ser.get("endianness")) != ("uint", 16, "little"):
        fail("manifest numeric type mismatch")
    for key in ("representation_class", "natural_record_kind", "source_format", "source_field"):
        if not ser.get(key):
            fail(f"manifest series missing {key}")

    plan = []
    for line in plan_path.read_text().splitlines():
        if line.strip() and not line.startswith("date\t"):
            f = line.split("\t")
            plan.append((f[0], f[1], int(f[2]), int(f[3]), f[5]))
    requested = [f"{y}{m:02d}{d:02d}" for y in (2024, 2025, 2026) for m in range(1, 13) for d in (1, 15)]
    if [p[1] for p in plan] != requested:
        fail("plan requested dates are not the 1st/15th of every month 2024-01..2026-12")
    for date, req, _, _, sha in plan:
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            fail(f"{date}: plan sha256 not pinned ({sha!r})")
        gap = abs((dt.datetime.strptime(date, "%Y%m%d") - dt.datetime.strptime(req, "%Y%m%d")).days)
        if gap > 3:
            fail(f"substitution {req}->{date} exceeds 3 days")
    if len({p[0] for p in plan}) != len(plan):
        fail("duplicate plan dates")

    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    if len(rows) != len(plan):
        fail(f"index rows {len(rows)} != plan {len(plan)}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"{p[0]}.bin" for p in plan):
        fail("sample files on disk do not match plan")

    seen: set[str] = set()
    total = 0
    caps = []
    for (date, req, off, length, sha), row in zip(plan, rows):
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{date}.bin"
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "uint",
               "bit_width": 16, "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * N,
               "value_count": N, "source_byte_offset": off, "source_byte_length": length}
        for k, v in exp.items():
            if row.get(k) != v:
                fail(f"{date}: index {k}={row.get(k)!r} expected {v!r}")
        buf = (data_root / "downloads" / DATASET_ID / "grib" / f"{date}.grib2").read_bytes()
        if len(buf) != length or length != MSG_LEN:
            fail(f"{date}: message length {len(buf)}")
        msha = hashlib.sha256(buf).hexdigest()
        if msha != sha:
            fail(f"{date}: message sha256 mismatch vs plan")
        if row.get("source_message_sha256") != msha:
            fail(f"{date}: index source_message_sha256 mismatch")
        secs = walk(buf)
        scan = check_layout(secs, date)
        if row.get("grib_scanning_mode") != scan:
            fail(f"{date}: scanning mode not recorded")
        ref = unpack_stream(secs[7][5:], N, WIDTH)
        sample = (data_root / rel).read_bytes()
        if sample != bytes(ref):
            fail(f"{date}: sample bytes differ from independent decode")
        vals = struct.unpack(f"<{N}H", sample)
        counts: dict[int, int] = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        lo, hi = min(counts), max(counts)
        top = max(counts.values()) / N
        if hi > CAP or hi == lo or len(counts) < 100 or hi < 256 or top >= 0.80:
            fail(f"{date}: degenerate/out of domain (min {lo} max {hi} distinct {len(counts)} top {top:.3f})")
        if (row.get("min"), row.get("max"), row.get("distinct_codes")) != (lo, hi, len(counts)):
            fail(f"{date}: index min/max/distinct mismatch")
        cap = counts.get(CAP, 0) / N
        if abs(row.get("cap_fraction", -1) - round(cap, 6)) > 1e-9:
            fail(f"{date}: index cap_fraction mismatch")
        digest = hashlib.sha256(sample).hexdigest()
        if digest in seen or row.get("sample_sha256") != digest:
            fail(f"{date}: duplicate sample or sample_sha256 mismatch")
        seen.add(digest)
        total += len(sample)
        caps.append(cap)
        print(f"ok {date} distinct={len(counts)} max={hi} cap15999={cap:.4f} top={top:.4f}", flush=True)

    if ser.get("sample_count") != len(rows) or ser.get("total_size_bytes") != total:
        fail(f"manifest sample_count/total_size_bytes {ser.get('sample_count')}/{ser.get('total_size_bytes')} "
             f"!= realized {len(rows)}/{total}")
    caps.sort()
    print(f"verified samples={len(rows)} bytes={total} cap_fraction min/median/max="
          f"{caps[0]:.4f}/{caps[len(caps) // 2]:.4f}/{caps[-1]:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
