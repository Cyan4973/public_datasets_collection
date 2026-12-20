#!/usr/bin/env python3
"""Independent verifier for ooi_rca_vel3db_mavs4_acoustic_path_counts_i16.

Re-derives every sample with a regex pattern scan of the port-agent stream
(not the build's sequential frame walker), splits the reassembled text with
its own record pattern (struct-unpacked hex words, not int(h, 16)), re-applies
the day screen and per-path health screen with its own constants, and checks
the sample bytes, the index, the manifest totals and the download plan
hashes. Exits non-zero on the first inconsistency.
"""
from __future__ import annotations

import argparse
import binascii
import collections
import datetime as dt
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ooi_rca_vel3db_mavs4_acoustic_path_counts_i16"
ALL_PATHS = {f"mavs4_path_{p}_velocity_counts_i16": k for k, p in enumerate("abcd")}
# Path C is health-screened (it counts toward the day screen) but not emitted:
# it is a Strict v2 sibling clone of path D.
SERIES = {sid: k for sid, k in ALL_PATHS.items() if "_c_" not in sid}
MIN_RECORDS = 82_080
MAX_NONREC = 0.002
MAX_SKIP = 0.001
FIRST_MAX, LAST_MIN, TOL = 600.0, 86400.0 - 600.0, 5.0
CORRUPT_ABS, MAX_CORRUPT = 4096, 0.01
MIN_DISTINCT, MAX_MODE, MAX_RUN, MIN_LATTICE = 48, 0.10, 600, 0.99
MIN_HEALTHY = 2
MIN_SAMPLES_PER_SERIES = 20

FRAME_RE = re.compile(rb"\xa3\x9d\x7a(.)(..)(..)(.{8})", re.DOTALL)
LINE_RE = re.compile(
    rb"[0-9]{2} [0-9]{2} [0-9]{4} [0-9]{2} [0-9]{2} [0-9]{2}\.[0-9]{2}"
    rb" ([0-9A-F]{4}) ([0-9A-F]{4}) ([0-9A-F]{4}) ([0-9A-F]{4})( +-?[0-9]+\.[0-9]+){8}")


def xor_ok(raw: bytes, pos: int, length: int, ck: int) -> bool:
    x = 0
    for b in raw[pos:pos + 6] + raw[pos + 8:pos + length]:
        x ^= b
    return x == ck


def scan(raw: bytes):
    """Pattern scan of non-overlapping XOR-valid frames; returns paths, times, counts."""
    text = bytearray()
    marks = []  # (offset in text, ntp seconds)
    covered = 0
    end_prev = 0
    for m in FRAME_RE.finditer(raw):
        pos = m.start()
        if pos < end_prev:
            continue
        (length,) = struct.unpack(">H", m.group(2))
        (ck,) = struct.unpack(">H", m.group(3))
        if length < 16 or pos + length > len(raw) or not xor_ok(raw, pos, length, ck):
            continue
        end_prev = pos + length
        covered += length
        if m.group(1) != b"\x01":
            continue
        marks.append((len(text), struct.unpack(">Q", m.group(4))[0] / 2**32 - 2208988800))
        text += raw[pos + 16:pos + length]
    vals = ([], [], [], [])
    ts = []
    nonrec = 0
    mi = 0
    start = 0
    data = bytes(text)
    while True:
        end = data.find(b"\r\n", start)
        if end < 0:
            if start < len(data):
                nonrec += 1
            break
        line = data[start:end]
        while mi + 1 < len(marks) and marks[mi + 1][0] <= start:
            mi += 1
        m = LINE_RE.fullmatch(line)
        if m:
            words = struct.unpack(">4h", binascii.unhexlify(b"".join(m.group(1, 2, 3, 4))))
            for k in range(4):
                vals[k].append(words[k])
            ts.append(marks[mi][1])
        elif line:
            nonrec += 1
        start = end + 2
    return vals, ts, nonrec, covered


def longest_run(a):
    best = run = 0
    prev = None
    for v in a:
        run = run + 1 if v == prev else 1
        prev = v
        best = max(best, run)
    return best


def healthy(v) -> bool:
    n = len(v)
    h = collections.Counter(v)
    res = collections.Counter(x & 7 for x in v)
    corrupt = sum(1 for x in v if abs(x) > CORRUPT_ABS)
    return (corrupt <= MAX_CORRUPT * n and len(h) >= MIN_DISTINCT and h.most_common(1)[0][1] <= MAX_MODE * n
            and longest_run(v) <= MAX_RUN and res.most_common(1)[0][1] >= MIN_LATTICE * n)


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
    plan = {(r["unit"], r["day"]): r for r in read_tsv(root / "downloads" / DATASET_ID / "download_plan.tsv")}
    index = [json.loads(ln) for ln in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if ln.strip()]
    by_key = {(r["series_id"], r["unit"], r["utc_day"]): r for r in index}
    if len(by_key) != len(index):
        fail("duplicate index rows")
    expected_files = {sid: set() for sid in SERIES}
    accepted_days = 0
    for src in sources:
        unit, day = src["unit"], src["day"]
        name = f"{unit}_{day}.bin"
        rec = plan.get((unit, day))
        if rec is None:
            fail(f"{unit} {day} missing from download_plan.tsv")
        if rec["status"] != "accepted":
            for sid in SERIES:
                if (sid, unit, day) in by_key or (root / "samples" / DATASET_ID / sid / name).exists():
                    fail(f"{unit} {day} was screen-rejected but has a sample")
            continue
        accepted_days += 1
        path = root / "downloads" / DATASET_ID / src["filename"]
        raw = path.read_bytes()
        if len(raw) != int(src["size_bytes"]):
            fail(f"{unit} {day}: size {len(raw)} != pinned {src['size_bytes']}")
        if hashlib.sha256(raw).hexdigest() != rec["sha256"]:
            fail(f"{unit} {day}: sha256 differs from download_plan.tsv")
        vals, ts, nonrec, covered = scan(raw)
        n = len(ts)
        if n < MIN_RECORDS:
            fail(f"{unit} {day}: {n} records")
        if nonrec > MAX_NONREC * n:
            fail(f"{unit} {day}: {nonrec} non-conforming lines")
        if len(raw) - covered > MAX_SKIP * len(raw):
            fail(f"{unit} {day}: {len(raw) - covered} bytes outside valid frames")
        d0 = dt.datetime.strptime(day, "%Y%m%d").replace(tzinfo=dt.timezone.utc).timestamp()
        if not (-TOL <= ts[0] - d0 <= FIRST_MAX) or not (LAST_MIN <= ts[-1] - d0 <= 86400 + TOL):
            fail(f"{unit} {day}: records span {ts[0] - d0:.1f}..{ts[-1] - d0:.1f} s, not a complete UTC day")
        ok = {sid: healthy(vals[k]) for sid, k in ALL_PATHS.items()}
        if sum(ok.values()) < MIN_HEALTHY:
            fail(f"{unit} {day}: fewer than {MIN_HEALTHY} healthy paths")
        for sid, k in SERIES.items():
            sp = root / "samples" / DATASET_ID / sid / name
            row = by_key.get((sid, unit, day))
            if not ok[sid]:
                if row is not None or sp.exists():
                    fail(f"{unit} {day} {sid}: unhealthy path was emitted")
                continue
            v = vals[k]
            blob = struct.pack(f"<{n}h", *v)
            if not sp.is_file() or sp.read_bytes() != blob:
                fail(f"{unit} {day} {sid}: sample bytes differ from the independent re-derivation")
            if row is None:
                fail(f"{unit} {day} {sid}: no index row")
            want = {"dataset_id": DATASET_ID, "series_id": sid, "sample_path": f"samples/{DATASET_ID}/{sid}/{name}",
                    "numeric_kind": "int", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                    "sample_size_bytes": 2 * n, "value_count": n, "min": min(v), "max": max(v),
                    "sha256": hashlib.sha256(blob).hexdigest(), "source_sha256": rec["sha256"]}
            for key, val in want.items():
                if row.get(key) != val:
                    fail(f"{unit} {day} {sid}: index {key}={row.get(key)!r} != {val!r}")
            expected_files[sid].add(name)
        print(f"verified unit={unit} day={day} records={n} nonconforming={nonrec} healthy="
              + "".join(p for p, sid in zip("ABCD", ALL_PATHS) if ok[sid]), flush=True)
    if len(index) != sum(len(s) for s in expected_files.values()):
        fail(f"index has {len(index)} rows, expected {sum(len(s) for s in expected_files.values())}")
    present = sorted(p.name for p in (root / "samples" / DATASET_ID).iterdir())
    if present != sorted(SERIES):
        fail(f"sample series directories {present} != {sorted(SERIES)}")
    for sid in SERIES:
        files = sorted(p.name for p in (root / "samples" / DATASET_ID / sid).glob("*"))
        if files != sorted(expected_files[sid]):
            fail(f"{sid}: stray or missing sample files")
        rows = [r for r in index if r["series_id"] == sid]
        tot = sum(r["sample_size_bytes"] for r in rows)
        if mseries[sid].get("sample_count") != len(rows) or mseries[sid].get("total_size_bytes") != tot:
            fail(f"{sid}: manifest sample_count/total_size_bytes {mseries[sid].get('sample_count')}/"
                 f"{mseries[sid].get('total_size_bytes')} != realized {len(rows)}/{tot}")
        if (mseries[sid].get("role") != "primary" or mseries[sid].get("bit_width") != 16
                or mseries[sid].get("numeric_kind") != "int" or mseries[sid].get("endianness") != "little"):
            fail(f"{sid}: manifest role/kind/width/endianness")
        if len(rows) < MIN_SAMPLES_PER_SERIES:
            fail(f"{sid}: only {len(rows)} samples")
    print(f"verify_ok days={accepted_days} rows={len(index)} "
          + " ".join(f"{sid}={len(expected_files[sid])}" for sid in SERIES))
    return 0


if __name__ == "__main__":
    sys.exit(main())
