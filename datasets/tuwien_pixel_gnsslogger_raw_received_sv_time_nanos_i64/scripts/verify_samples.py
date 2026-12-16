#!/usr/bin/env python3
"""Independent verification of the ReceivedSvTimeNanos int64 samples.

Does not import the build code: re-parses each range-fetched ZIP member
(own local-header walk, one-shot raw inflate, CRC-32), re-reads the GnssLogger
text with the csv module, re-applies the same row policy, and requires the
re-derived int64 stream to equal every sample file byte for byte. Also checks
the index rows, the manifest totals, floors and degeneracy.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "tuwien_pixel_gnsslogger_raw_received_sv_time_nanos_i64"
SERIES_ID = "received_sv_time_nanos_i64"
WEEK = 604_800_000_000_000
BDS_OFFSET = 14_000_000_000
CONST_OK = (1, 4, 5, 6)
TOW_BITS = 0x0008 | 0x4000
TRAVEL_MAX = 300_000_000
EXPECTED_SAMPLES = 84


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def is_int(s: str) -> bool:
    t = s[1:] if s.startswith("-") else s
    return t.isdigit() and t.isascii()


def to_float(s: str):
    try:
        return float(s)
    except ValueError:
        return None


def member_text(raw: bytes, name: str, crc: int, csize: int, usize: int) -> str:
    if struct.unpack_from("<I", raw, 0)[0] != 0x04034B50:
        fail(f"{name}: no local header signature")
    nl, el = struct.unpack_from("<HH", raw, 26)
    body = raw[30 + nl + el:]
    if len(body) != csize:
        fail(f"{name}: compressed length {len(body)} != {csize}")
    d = zlib.decompressobj(-15)
    data = d.decompress(body) + d.flush()
    if not d.eof or d.unused_data or len(data) != usize or zlib.crc32(data) != crc:
        fail(f"{name}: inflate/CRC mismatch")
    return data.decode("utf-8")


def derive(text: str, name: str) -> tuple[list[int], int, int, str]:
    phone = None
    hdr = None
    out: list[int] = []
    candidates = dropped = 0
    for rec in csv.reader(io.StringIO(text)):
        if not rec:
            continue
        first = rec[0]
        if first.startswith("# Version: v3.1.1.1"):
            line = ",".join(rec)
            is7 = "Model: Pixel 7 Pro" in line and "BCM4776" in line
            is9 = "Model: Pixel 9a" in line and "S.LSI" in line
            if is7 != is9:
                phone = "Pixel_7pro" if is7 else "Pixel_9a"
            continue
        if first == "# Raw":
            hdr = {k: i for i, k in enumerate(rec)}
            width = len(rec)
            continue
        if first != "Raw":
            continue
        if hdr is None:
            fail(f"{name}: Raw before header")
        if len(rec) != width:
            continue
        ct_s, st_s = rec[hdr["ConstellationType"]], rec[hdr["State"]]
        if not (is_int(ct_s) and is_int(st_s)):
            continue
        if int(ct_s) not in CONST_OK or (int(st_s) & TOW_BITS) == 0:
            continue
        candidates += 1
        v_s = rec[hdr["ReceivedSvTimeNanos"]]
        tn_s, fb_s = rec[hdr["TimeNanos"]], rec[hdr["FullBiasNanos"]]
        bias, toff = to_float(rec[hdr["BiasNanos"]]), to_float(rec[hdr["TimeOffsetNanos"]])
        if not (is_int(v_s) and is_int(tn_s) and is_int(fb_s)) or bias is None or toff is None:
            dropped += 1
            continue
        v = int(v_s)
        rx = int(tn_s) - int(fb_s) + round(toff - bias) - (BDS_OFFSET if int(ct_s) == 5 else 0)
        if v < 0 or v >= WEEK or not (0 < (rx - v) % WEEK < TRAVEL_MAX):
            dropped += 1
            continue
        out.append(v)
    if phone is None:
        fail(f"{name}: device header is neither Pixel 7 Pro/BCM4776 nor Pixel 9a/S.LSI")
    if dropped > 0.01 * max(candidates, 1):
        fail(f"{name}: {dropped}/{candidates} rows dropped")
    return out, candidates, dropped, phone


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", required=True)
    ap.add_argument("--members-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    lines = Path(a.table).read_text(encoding="utf-8").splitlines()[1:]
    table = {}
    for line in lines:
        f = line.split("\t")
        table[f[0]] = (int(f[1], 16), int(f[2]), int(f[3]), int(f[5]), int(f[6]))
    if len(table) != EXPECTED_SAMPLES:
        fail(f"pinned table has {len(table)} members")
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    by_member = {r["source_member"]: r for r in rows}
    if len(rows) != EXPECTED_SAMPLES or set(by_member) != set(table):
        fail(f"index has {len(rows)} rows / members differ from pinned table")
    series_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in series_dir.glob("*"))
    if len(on_disk) != EXPECTED_SAMPLES:
        fail(f"{len(on_disk)} files in {series_dir}")
    total_vals = total_bytes = 0
    counts = []
    hashes = set()
    sessions: dict[tuple[str, str], list[str]] = {}
    for member in sorted(table):
        crc, csize, usize, start, end = table[member]
        parts = member.split("/")
        dd, mm, yy = parts[1].split("_")
        local = Path(a.members_dir) / f"{yy}-{mm}-{dd}_{parts[2]}_{parts[3]}.zipmember"
        raw = local.read_bytes()
        if len(raw) != end - start + 1:
            fail(f"{local}: size {len(raw)}")
        vals, cand, drop, phone = derive(member_text(raw, member, crc, csize, usize), member)
        sessions.setdefault((parts[1], parts[2]), []).append(phone)
        want_path = f"samples/{DATASET_ID}/{SERIES_ID}/{yy}-{mm}-{dd}_{parts[2]}_{phone.lower()}.bin"
        expect = struct.pack(f"<{len(vals)}q", *vals)
        r = by_member[member]
        if r["sample_path"] != want_path or r.get("device") != phone:
            fail(f"{member}: index path/device {r['sample_path']}/{r.get('device')} != header-derived {want_path}/{phone}")
        sp = root / r["sample_path"]
        got = sp.read_bytes()
        if got != expect:
            fail(f"{sp}: bytes differ from independent re-derivation ({len(got)} vs {len(expect)})")
        for k, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                        ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                        ("sample_size_bytes", len(got)), ("value_count", len(vals)),
                        ("min", min(vals)), ("max", max(vals)),
                        ("sha256", hashlib.sha256(got).hexdigest())):
            if r.get(k) != want:
                fail(f"{sp}: index {k}={r.get(k)!r} != {want!r}")
        if len(vals) < 1000:
            fail(f"{sp}: {len(vals)} values < 1000")
        distinct = len(set(vals))
        if distinct < 0.5 * len(vals) or max(vals) - min(vals) < 10**9:
            fail(f"{sp}: degenerate (distinct={distinct}, span={max(vals) - min(vals)})")
        if r["sha256"] in hashes:
            fail(f"{sp}: duplicate sample content")
        hashes.add(r["sha256"])
        total_vals += len(vals)
        total_bytes += len(got)
        counts.append(len(vals))
        print(f"ok {sp.name} values={len(vals)} candidates={cand} dropped={drop} distinct={distinct}")
    for key, phones in sorted(sessions.items()):
        if sorted(phones) != ["Pixel_7pro", "Pixel_9a"]:
            fail(f"session {key}: header devices {phones}, expected one per phone")
    counts.sort()
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    if total_vals < 10000 or median < 1000:
        fail(f"floors: total={total_vals} median={median}")
    man = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series")
    if prim[0]["sample_count"] != n or prim[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {n}/{total_bytes}")
    print(f"verify summary samples={n} values={total_vals} bytes={total_bytes} "
          f"min={counts[0]} median={median} max={counts[-1]}")


if __name__ == "__main__":
    main()
