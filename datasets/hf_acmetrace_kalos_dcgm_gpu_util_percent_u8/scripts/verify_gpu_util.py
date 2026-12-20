#!/usr/bin/env python3
"""Independently re-derive and check the AcmeTrace Kalos GPU-utilization samples.

Separate code path from build_gpu_util.py: binary line iteration with
bytes.split(b","), timestamps parsed by a regex into UTC epoch seconds
(calendar.timegm minus the printed offset), cells parsed with float(), runs
accumulated in bytearrays. Applies the same policy (split at blank cells and
at timestamp steps != step; keep runs >= min-segment that are non-constant and
not byte-identical to an earlier kept run, in close order) and checks:
every sample file byte for byte, every index row field, the dropped-segment
list, ingest_stats totals, no stray files, no constant sample, manifest
sample_count/total_size_bytes, and minimum scope.
"""

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import math
import re
import sys
import tomllib
from pathlib import Path

SERIES_ID = "gpu_util_percent_u8"
TS_RE = re.compile(rb"(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)([+-])(\d\d):(\d\d)")
COL_RE = re.compile(rb"172\.31\.\d{1,3}\.\d{1,3}-([0-7])")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def epoch(tok: bytes) -> int:
    m = TS_RE.fullmatch(tok)
    if not m:
        fail(f"bad timestamp {tok!r}")
    y, mo, d, hh, mi, ss = (int(g) for g in m.groups()[:6])
    off = (int(m.group(8)) * 3600 + int(m.group(9)) * 60) * (1 if m.group(7) == b"+" else -1)
    return calendar.timegm((y, mo, d, hh, mi, ss, 0, 0, 0)) - off


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--expect-columns", type=int, required=True)
    ap.add_argument("--step-seconds", type=int, required=True)
    ap.add_argument("--min-segment", type=int, required=True)
    ap.add_argument("--min-samples", type=int, required=True)
    args = ap.parse_args()

    ds = args.dataset_id
    root = Path(args.data_root)
    sample_dir = root / "samples" / ds / SERIES_ID
    ncols = args.expect_columns

    expected: dict[str, dict] = {}   # name -> derived index row (subset)
    dropped: list[tuple] = []
    seen: dict[str, str] = {}
    hist = [0] * 101
    totals = {"blank": 0, "filled": 0, "rows": 0, "gaps": 0,
              "short": 0, "constant": 0, "duplicate": 0}

    bufs: list[bytearray | None] = [None] * ncols
    starts = [0] * ncols
    start_ts = [b""] * ncols
    gpu = [0] * ncols
    last_ts = b""

    def finish(j: int, reason: str) -> None:
        b = bytes(bufs[j])
        bufs[j] = None
        n = len(b)
        col = j + 1
        st = starts[j]
        if n < args.min_segment:
            totals["short"] += 1
            dropped.append((col, st, n, "short", ""))
            return
        lo, hi = min(b), max(b)
        if lo == hi:
            totals["constant"] += 1
            dropped.append((col, st, n, "constant", str(lo)))
            return
        h = hashlib.sha256(b).hexdigest()
        name = f"c{col:04d}_r{st:06d}.u8"
        if h in seen:
            totals["duplicate"] += 1
            dropped.append((col, st, n, "duplicate", seen[h]))
            return
        seen[h] = name
        for v in set(b):
            hist[v] += b.count(v)
        expected[name] = {
            "value_count": n, "sample_size_bytes": n, "source_column": col,
            "gpu_index": gpu[j], "start_row": st, "end_row": st + n - 1,
            "start_time": start_ts[j].decode(), "end_time": last_ts.decode(),
            "end_reason": reason, "min": lo, "max": hi, "sha256": h,
            "zero_count": b.count(0), "hundred_count": b.count(100),
            "distinct_values": len(set(b)),
        }

    with open(args.source, "rb") as fh:
        head = fh.readline()
        if not head.endswith(b"\n") or b"\r" in head:
            fail("header line not LF-terminated")
        names = head[:-1].split(b",")
        if len(names) != ncols + 1 or names[0] != b"Time":
            fail(f"header has {len(names)} fields")
        if len(set(names)) != len(names):
            fail("duplicate column names")
        for j, nm in enumerate(names[1:]):
            m = COL_RE.fullmatch(nm)
            if not m:
                fail(f"bad column name {nm!r}")
            gpu[j] = int(m.group(1))
        prev = None
        row_no = 0
        cache: dict[bytes, int] = {}
        for line in fh:
            row_no += 1
            if not line.endswith(b"\n") or b"\r" in line:
                fail(f"row {row_no} not LF-terminated")
            cells = line[:-1].split(b",")
            if len(cells) != ncols + 1:
                fail(f"row {row_no} has {len(cells)} fields")
            t = epoch(cells[0])
            if prev is not None:
                if t <= prev:
                    fail(f"row {row_no} timestamp not increasing")
                if t - prev != args.step_seconds:
                    totals["gaps"] += 1
                    for j in range(ncols):
                        if bufs[j] is not None:
                            finish(j, "time_gap")
            prev = t
            for j in range(ncols):
                c = cells[j + 1]
                if c == b"":
                    totals["blank"] += 1
                    if bufs[j] is not None:
                        finish(j, "blank")
                    continue
                v = cache.get(c)
                if v is None:
                    f = float(c)
                    if not math.isfinite(f) or f != math.floor(f) or f < 0 or f > 100:
                        fail(f"row {row_no} col {j + 1}: invalid value {c!r}")
                    v = cache[c] = int(f)
                totals["filled"] += 1
                if bufs[j] is None:
                    bufs[j] = bytearray()
                    starts[j] = row_no
                    start_ts[j] = cells[0]
                bufs[j].append(v)
            last_ts = cells[0]
        totals["rows"] = row_no
        for j in range(ncols):
            if bufs[j] is not None:
                finish(j, "eof")
    print(f"re-derived rows={totals['rows']} kept={len(expected)} short={totals['short']} "
          f"constant={totals['constant']} duplicate={totals['duplicate']} gaps={totals['gaps']}")

    # Index rows.
    idx_path = root / "index" / ds / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    if len(rows) != len(expected):
        fail(f"index has {len(rows)} rows, re-derived {len(expected)}")
    by_name = {}
    for r in rows:
        name = r["sample_path"].rsplit("/", 1)[-1]
        if r["sample_path"] != f"samples/{ds}/{SERIES_ID}/{name}":
            fail(f"bad sample_path {r['sample_path']}")
        if name in by_name:
            fail(f"duplicate index row {name}")
        by_name[name] = r
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"],
                r["endianness"], r["element_size_bytes"]) != (ds, SERIES_ID, "uint", 8, "little", 1):
            fail(f"{name}: bad type fields")
        exp = expected.get(name)
        if exp is None:
            fail(f"index row {name} not re-derived")
        for k, v in exp.items():
            if r.get(k) != v:
                fail(f"{name}: field {k} index={r.get(k)!r} derived={v!r}")
    order = [(r["source_column"], r["start_row"]) for r in rows]
    if order != sorted(order):
        fail("index not sorted by (source_column, start_row)")

    # Sample files.
    on_disk = {p.name for p in sample_dir.iterdir()}
    if on_disk != set(expected):
        fail(f"stray or missing sample files: extra={sorted(on_disk - set(expected))[:5]} "
             f"missing={sorted(set(expected) - on_disk)[:5]}")
    total_bytes = 0
    for name, exp in expected.items():
        data = (sample_dir / name).read_bytes()
        if len(data) != exp["value_count"] or hashlib.sha256(data).hexdigest() != exp["sha256"]:
            fail(f"{name}: bytes differ from re-derivation")
        if min(data) == max(data):
            fail(f"{name}: constant sample")
        total_bytes += len(data)

    # Dropped list.
    dropped.sort()
    lines = (root / "filtered" / ds / "dropped_segments.tsv").read_text().splitlines()
    if lines[0] != "source_column\tstart_row\tlength\treason\tdetail":
        fail("dropped_segments.tsv header")
    if lines[1:] != ["\t".join(str(x) for x in d) for d in dropped]:
        fail("dropped_segments.tsv differs from re-derivation")

    # Stats.
    st = json.loads((root / "filtered" / ds / "ingest_stats.json").read_text())
    checks = {
        "rows": totals["rows"], "blank_cells": totals["blank"], "filled_cells": totals["filled"],
        "kept_samples": len(expected), "kept_values": total_bytes,
        "dropped_short_segments": totals["short"], "dropped_constant_segments": totals["constant"],
        "dropped_duplicate_segments": totals["duplicate"], "kept_value_histogram": hist,
    }
    for k, v in checks.items():
        if st.get(k) != v:
            fail(f"ingest_stats {k}={st.get(k)!r} derived={v!r}")
    if len(st["time_gaps"]) != totals["gaps"]:
        fail("time gap count mismatch")

    # Manifest.
    man = tomllib.loads(Path(args.manifest).read_text())
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must have exactly one primary series gpu_util_percent_u8")
    if prim[0]["sample_count"] != len(expected) or prim[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {len(expected)}/{total_bytes}")

    # Scope / degeneracy.
    if len(expected) < args.min_samples:
        fail(f"only {len(expected)} samples")
    sizes = sorted(e["value_count"] for e in expected.values())
    if sizes[len(sizes) // 2] < 1000:
        fail("median sample below 1,000 values")
    distinct_total = sum(1 for c in hist if c)
    if distinct_total < 90:
        fail(f"only {distinct_total} distinct values over all samples")
    if max(hist) / total_bytes >= 0.8:
        fail("one value fills >= 80% of all kept values")
    print(f"verify ok samples={len(expected)} bytes={total_bytes} median={sizes[len(sizes)//2]} "
          f"share0={hist[0]/total_bytes:.4f} share100={hist[100]/total_bytes:.4f} distinct={distinct_total}")


if __name__ == "__main__":
    main()
