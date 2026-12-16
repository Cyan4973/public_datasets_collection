#!/usr/bin/env python3
"""Independent verifier for ooi_rs01sbps_sf01a_ctdpf_sbe16plus_raw_counts_u32.

Re-derives every sample with a regex pattern scan of the port-agent stream
(not the build's sequential frame walker), re-applies the day screen with its
own constants, and checks the sample bytes, the index, the manifest totals and
the download plan hashes. Exits non-zero on the first inconsistency class.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ooi_rs01sbps_sf01a_ctdpf_sbe16plus_raw_counts_u32"
SERIES = {"ctdpf_temperature_adc_counts_u32": 0, "ctdpf_conductivity_freq_x256_u32": 1,
          "ctdpf_pressure_adc_counts_u32": 2}
RANGES = [(150_000, 700_000), (1_100_000, 1_800_000), (450_000, 850_000)]
MIN_RECORDS = 82_000
MAX_NONREC = 0.002
FIRST_MAX, LAST_MIN, TOL = 600.0, 86400.0 - 600.0, 5.0
MIN_P_SPAN = 60_000
MIN_DISTINCT, MAX_MODE, MAX_RUN = 1000, 0.05, 1800

FRAME_RE = re.compile(rb"\xa3\x9d\x7a(.)(..)(..)(.{8})", re.DOTALL)


def xor_ok(raw: bytes, pos: int, length: int, ck: int) -> bool:
    x = 0
    for b in raw[pos:pos + 6] + raw[pos + 8:pos + length]:
        x ^= b
    return x == ck


def scan(raw: bytes):
    """Pattern scan: every XOR-valid port-agent frame not overlapping an earlier one."""
    vals = ([], [], [])
    ts_list = []
    nonrec = other = 0
    covered = 0
    end_prev = 0
    for m in FRAME_RE.finditer(raw):
        pos = m.start()
        if pos < end_prev:
            continue
        ftype = m.group(1)[0]
        (length,) = struct.unpack(">H", m.group(2))
        (ck,) = struct.unpack(">H", m.group(3))
        if length < 16 or pos + length > len(raw) or not xor_ok(raw, pos, length, ck):
            continue
        end_prev = pos + length
        covered += length
        if ftype != 1:
            continue
        body = raw[pos + 16:pos + length]
        s = body.strip(b"\r\n")
        if len(s) == 26 and all(c in b"0123456789ABCDEF" for c in s):
            for k in range(3):
                vals[k].append(int(s[6 * k:6 * k + 6], 16))
            ts_list.append(struct.unpack(">Q", m.group(4))[0] / 2**32 - 2208988800)
        elif s and all(c in b"0123456789abcdefABCDEF" for c in s) and len(s) > 26:
            other += 1
        else:
            nonrec += 1
    return vals, ts_list, nonrec, other, covered


def longest_run(a):
    best = run = 0
    prev = None
    for v in a:
        run = run + 1 if v == prev else 1
        prev = v
        best = max(best, run)
    return best


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_tsv(path: Path):
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    dd = Path(a.data_dir)
    root = dd if dd.is_absolute() else Path(a.repo_root) / dd
    recipe = Path(a.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    if manifest["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != set(SERIES):
        fail(f"manifest series {sorted(mseries)} != {sorted(SERIES)}")
    sources = read_tsv(recipe / "sources.tsv")
    plan = {r["day"]: r for r in read_tsv(root / "downloads" / DATASET_ID / "download_plan.tsv")}
    index = [json.loads(ln) for ln in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if ln.strip()]
    by_key = {(r["series_id"], r["utc_day"]): r for r in index}
    if len(by_key) != len(index):
        fail("duplicate index rows")
    accepted_days = []
    for src in sources:
        day = src["day"]
        rec = plan.get(day)
        if rec is None:
            fail(f"{day} missing from download_plan.tsv")
        if rec["status"] != "accepted":
            for sid in SERIES:
                if (sid, day) in by_key or (root / "samples" / DATASET_ID / sid / f"{day}.bin").exists():
                    fail(f"{day} was screen-rejected but has a sample")
            continue
        accepted_days.append(day)
        path = root / "downloads" / DATASET_ID / src["filename"]
        raw = path.read_bytes()
        if len(raw) != int(src["size_bytes"]):
            fail(f"{day}: size {len(raw)} != pinned {src['size_bytes']}")
        if hashlib.sha256(raw).hexdigest() != rec["sha256"]:
            fail(f"{day}: sha256 differs from download_plan.tsv")
        vals, ts, nonrec, other, covered = scan(raw)
        n = len(ts)
        if other:
            fail(f"{day}: {other} frames with another hex layout")
        if n < MIN_RECORDS:
            fail(f"{day}: {n} records")
        if nonrec > MAX_NONREC * n:
            fail(f"{day}: {nonrec} non-conforming type-1 frames")
        if len(raw) - covered > 0.001 * len(raw):
            fail(f"{day}: {len(raw) - covered} bytes outside valid frames")
        d0 = dt.datetime.strptime(day, "%Y%m%d").replace(tzinfo=dt.timezone.utc).timestamp()
        if not (-TOL <= ts[0] - d0 <= FIRST_MAX) or not (LAST_MIN <= ts[-1] - d0 <= 86400 + TOL):
            fail(f"{day}: records span {ts[0] - d0:.1f}..{ts[-1] - d0:.1f} s, not a complete UTC day")
        if max(vals[2]) - min(vals[2]) < MIN_P_SPAN:
            fail(f"{day}: pressure span below {MIN_P_SPAN}")
        for sid, k in SERIES.items():
            v = vals[k]
            lo, hi = RANGES[k]
            if min(v) < lo or max(v) > hi or max(v) >= 1 << 24:
                fail(f"{day} {sid}: range {min(v)}..{max(v)}")
            h = collections.Counter(v)
            if len(h) < MIN_DISTINCT or h.most_common(1)[0][1] > MAX_MODE * n or longest_run(v) > MAX_RUN:
                fail(f"{day} {sid}: degenerate (distinct={len(h)})")
            blob = struct.pack(f"<{n}I", *v)
            sp = root / "samples" / DATASET_ID / sid / f"{day}.bin"
            if not sp.is_file() or sp.read_bytes() != blob:
                fail(f"{day} {sid}: sample bytes differ from the independent re-derivation")
            row = by_key.get((sid, day))
            if row is None:
                fail(f"{day} {sid}: no index row")
            want = {"dataset_id": DATASET_ID, "series_id": sid, "sample_path": f"samples/{DATASET_ID}/{sid}/{day}.bin",
                    "numeric_kind": "uint", "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                    "sample_size_bytes": 4 * n, "value_count": n, "min": min(v), "max": max(v),
                    "sha256": hashlib.sha256(blob).hexdigest(), "source_sha256": rec["sha256"]}
            for key, val in want.items():
                if row.get(key) != val:
                    fail(f"{day} {sid}: index {key}={row.get(key)!r} != {val!r}")
        print(f"verified day={day} records={n} nonconforming={nonrec} "
              f"T={min(vals[0])}..{max(vals[0])} C={min(vals[1])}..{max(vals[1])} P={min(vals[2])}..{max(vals[2])}",
              flush=True)
    if len(index) != len(accepted_days) * len(SERIES):
        fail(f"index has {len(index)} rows, expected {len(accepted_days) * len(SERIES)}")
    for sid in SERIES:
        files = sorted(p.name for p in (root / "samples" / DATASET_ID / sid).glob("*"))
        if files != sorted(f"{d}.bin" for d in accepted_days):
            fail(f"{sid}: stray or missing sample files")
        rows = [r for r in index if r["series_id"] == sid]
        tot = sum(r["sample_size_bytes"] for r in rows)
        if mseries[sid].get("sample_count") != len(rows) or mseries[sid].get("total_size_bytes") != tot:
            fail(f"{sid}: manifest sample_count/total_size_bytes {mseries[sid].get('sample_count')}/"
                 f"{mseries[sid].get('total_size_bytes')} != realized {len(rows)}/{tot}")
        if mseries[sid].get("role") != "primary" or mseries[sid].get("bit_width") != 32 or mseries[sid].get("numeric_kind") != "uint":
            fail(f"{sid}: manifest role/kind/width")
    if len(accepted_days) < 20:
        fail(f"only {len(accepted_days)} accepted days")
    print(f"verify_ok days={len(accepted_days)} rows={len(index)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
