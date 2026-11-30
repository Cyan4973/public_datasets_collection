#!/usr/bin/env python3
"""Independently re-derive and check the webget bytes_sec uint32 samples.

Separate code path from the builder: in-process tarfile 'r|gz' decompression
(no pigz), datetime parsing to epoch seconds, and a composite sort key
(epoch_seconds << 24 | per-unit source sequence). Same policy as build:
successes>0 and failures==0, dtime in 2023-01, non-empty integer bytes_sec,
units with at least 1000 kept fetches, dominant value share <= 0.5.
Every sample file must match the re-derived bytes exactly; the index and the
manifest totals must agree; floors and degeneracy are checked.
"""
from __future__ import annotations

import argparse
import calendar
import collections
import csv
import hashlib
import io
import json
import struct
import sys
import tarfile
import time
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "fcc_mba_samknows_webget_throughput_u32"
SERIES_ID = "webget_bytes_sec_u32"
MIN_ROWS = 1000
MAX_DOMINANT_SHARE = 0.5



class _RawMember(io.RawIOBase):
    """Non-seekable raw adapter so TextIOWrapper can read a streamed tar member."""

    def __init__(self, fh):
        self._fh = fh

    def readable(self):
        return True

    def readinto(self, buf):
        data = self._fh.read(len(buf))
        n = len(data)
        buf[:n] = data
        return n


def open_member_text(fh):
    return io.TextIOWrapper(io.BufferedReader(_RawMember(fh), 1 << 20), encoding="utf-8", newline="")

def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True)
    ap.add_argument("--member", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID

    seq_keys: dict[str, array] = {}
    seq_vals: dict[str, array] = {}
    rows = kept = 0
    found = False
    with tarfile.open(args.archive, mode="r|gz", bufsize=1 << 20) as tar:
        for info in tar:
            if info.name != args.member:
                continue
            found = True
            reader = csv.DictReader(open_member_text(tar.extractfile(info)))
            for rec in reader:
                rows += 1
                if None in rec or any(v is None for v in rec.values()):
                    continue  # wrong field count
                try:
                    succ = int(rec["successes"])
                    fails = int(rec["failures"])
                except ValueError:
                    continue
                if succ <= 0 or fails != 0:
                    continue
                unit = rec["unit_id"]
                if not unit.isdigit():
                    continue
                try:
                    tm = time.strptime(rec["dtime"], "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    continue
                if (tm.tm_year, tm.tm_mon) != (2023, 1):
                    continue
                b = rec["bytes_sec"]
                if b == "":
                    continue
                if not b.isdigit():
                    fail(f"non-integer bytes_sec {b!r}")
                v = int(b)
                if v > 0xFFFFFFFF:
                    fail(f"bytes_sec overflow {v}")
                ka = seq_keys.setdefault(unit, array("Q"))
                va = seq_vals.setdefault(unit, array("I"))
                ka.append((calendar.timegm(tm) << 24) | len(va))
                va.append(v)
                kept += 1
            break
    if not found:
        fail(f"member {args.member} absent")
    print(f"rederive rows={rows} kept={kept} units={len(seq_keys)}", flush=True)

    expected: dict[int, bytes] = {}
    for unit, ka in seq_keys.items():
        va = seq_vals[unit]
        if len(va) < MIN_ROWS:
            continue
        ordered = array("I", (va[k & 0xFFFFFF] for k in sorted(ka)))
        top = collections.Counter(ordered).most_common(1)[0][1]
        if top > MAX_DOMINANT_SHARE * len(ordered) or min(ordered) == max(ordered):
            continue
        expected[int(unit)] = struct.pack(f"<{len(ordered)}I", *ordered)

    index_rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index_rows) != len(expected):
        fail(f"index has {len(index_rows)} rows, re-derived {len(expected)} units")
    seen_paths = set()
    sizes = []
    distinct_global: set[int] = set()
    for r in index_rows:
        for k, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                        ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if r.get(k) != want:
                fail(f"index field {k}={r.get(k)!r} in {r.get('sample_path')}")
        unit = int(r["unit_id"])
        if unit not in expected:
            fail(f"unexpected unit {unit} in index")
        path = data_root / r["sample_path"]
        if path.parent != samples_dir:
            fail(f"sample outside series dir: {path}")
        raw = path.read_bytes()
        if raw != expected[unit]:
            fail(f"sample bytes differ from re-derivation for unit {unit}")
        n = len(raw) // 4
        if r["sample_size_bytes"] != len(raw) or r["value_count"] != n or len(raw) % 4:
            fail(f"size/count mismatch for unit {unit}")
        if r["sha256"] != hashlib.sha256(raw).hexdigest():
            fail(f"sha256 mismatch for unit {unit}")
        vals = struct.unpack(f"<{n}I", raw)
        if min(vals) == max(vals):
            fail(f"constant sample unit {unit}")
        if r["min"] != min(vals) or r["max"] != max(vals):
            fail(f"min/max mismatch unit {unit}")
        distinct_global.update(vals[:: max(1, n // 200)])
        seen_paths.add(path.name)
        sizes.append(n)
    on_disk = {p.name for p in samples_dir.iterdir()}
    if on_disk != seen_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ seen_paths)[:5]}")

    sizes.sort()
    total_values = sum(sizes)
    total_bytes = 4 * total_values
    median = sizes[len(sizes) // 2]
    if not (total_values >= 10000 or total_bytes >= 100_000):
        fail("aggregate floor not met")
    if median < 1000:
        fail(f"median sample values {median} < 1000")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB cap")
    if len(distinct_global) < 1000:
        fail(f"series looks degenerate: only {len(distinct_global)} distinct sampled values")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series entry missing")
    if series[0]["sample_count"] != len(sizes) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest counts stale: manifest=({series[0]['sample_count']},{series[0]['total_size_bytes']}) "
             f"realized=({len(sizes)},{total_bytes})")
    print(json.dumps({"verify": "ok", "samples": len(sizes), "total_values": total_values,
                      "total_bytes": total_bytes, "median_values": median, "min_values": sizes[0],
                      "max_values": sizes[-1], "distinct_sampled_values": len(distinct_global)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
