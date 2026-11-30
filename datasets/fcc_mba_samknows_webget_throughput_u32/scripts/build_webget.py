#!/usr/bin/env python3
"""Build per-whitebox uint32 bytes_sec series from the FCC MBA raw archive.

Streams the local tar.gz (pigz/gzip -> tarfile 'r|'), reads only the member
202301/curr_webget.csv, keeps successful fetches (successes>0 and
failures==0) whose dtime lies in 2023-01, and writes one little-endian
uint32 sample per unit_id with its fetches in dtime order (ties keep source
row order). Units with fewer than MIN_ROWS kept fetches, or whose series is
degenerate (one value covering more than MAX_DOMINANT_SHARE of it), are
skipped and counted.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
from array import array
from pathlib import Path

DATASET_ID = "fcc_mba_samknows_webget_throughput_u32"
SERIES_ID = "webget_bytes_sec_u32"
MIN_ROWS = 1000
MAX_DOMINANT_SHARE = 0.5
MAX_MALFORMED_SHARE = 0.001
MONTH_PREFIX = "2023-01-"
INT_RE = re.compile(r"^[0-9]+$")
DTIME_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})$")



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

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True)
    ap.add_argument("--member", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()

    data_root = Path(args.data_root)
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"

    tool = shutil.which("pigz") or shutil.which("gzip")
    if not tool:
        raise SystemExit("FATAL: neither pigz nor gzip found")
    proc = subprocess.Popen([tool, "-dc", args.archive], stdout=subprocess.PIPE, bufsize=1 << 20)

    keys: dict[str, array] = {}
    vals: dict[str, array] = {}
    stats = collections.Counter()
    target_kept = collections.Counter()  # bookkeeping only; target is never emitted
    header: list[str] = []
    found = False
    with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
        for info in tar:
            if info.name != args.member or not info.isfile():
                continue
            found = True
            text = open_member_text(tar.extractfile(info))
            reader = csv.reader(text)
            header = next(reader)
            iu, idt, ib = header.index("unit_id"), header.index("dtime"), header.index("bytes_sec")
            itg = header.index("target")
            isu, ifa = header.index("successes"), header.index("failures")
            width = len(header)
            for row in reader:
                stats["rows"] += 1
                if len(row) != width:
                    stats["malformed_width"] += 1
                    continue
                s, f = row[isu], row[ifa]
                if not (INT_RE.match(s) and INT_RE.match(f)):
                    stats["malformed_success_fields"] += 1
                    continue
                if int(s) <= 0 or int(f) != 0:
                    stats["dropped_not_success"] += 1
                    continue
                unit = row[iu]
                if not INT_RE.match(unit):
                    stats["malformed_unit_id"] += 1
                    continue
                dt = row[idt]
                if not DTIME_RE.match(dt):
                    stats["malformed_dtime"] += 1
                    continue
                if not dt.startswith(MONTH_PREFIX):
                    stats["dropped_out_of_month"] += 1
                    continue
                b = row[ib]
                if b == "":
                    stats["dropped_empty_bytes_sec"] += 1
                    continue
                if not INT_RE.match(b):
                    raise SystemExit(f"FATAL: non-integer bytes_sec {b!r} on kept row; refusing to round")
                v = int(b)
                if v > 0xFFFFFFFF:
                    raise SystemExit(f"FATAL: bytes_sec {v} overflows uint32")
                key = int(dt[0:4] + dt[5:7] + dt[8:10] + dt[11:13] + dt[14:16] + dt[17:19])
                ka = keys.get(unit)
                if ka is None:
                    ka = keys[unit] = array("Q")
                    vals[unit] = array("I")
                ka.append(key)
                vals[unit].append(v)
                stats["kept"] += 1
                target_kept[row[itg]] += 1
            break
    proc.stdout.close()
    proc.terminate()
    proc.wait()
    if not found:
        raise SystemExit(f"FATAL: member {args.member} not found in {args.archive}")
    malformed = sum(stats[k] for k in ("malformed_width", "malformed_success_fields", "malformed_unit_id", "malformed_dtime"))
    if stats["rows"] == 0 or malformed > MAX_MALFORMED_SHARE * stats["rows"]:
        raise SystemExit(f"FATAL: malformed rows {malformed} of {stats['rows']} exceed policy")

    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    samples_dir.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows_out = []
    skipped_short = skipped_degenerate = 0
    for unit in sorted(keys, key=int):
        ka, va = keys[unit], vals[unit]
        n = len(va)
        if n < MIN_ROWS:
            skipped_short += 1
            continue
        order = sorted(range(n), key=ka.__getitem__)
        out = array("I", (va[i] for i in order))
        top = collections.Counter(out).most_common(1)[0][1]
        if top > MAX_DOMINANT_SHARE * n or min(out) == max(out):
            skipped_degenerate += 1
            continue
        if sys.byteorder != "little":
            out.byteswap()
        raw = out.tobytes()
        path = samples_dir / f"unit_{int(unit):06d}.bin"
        path.write_bytes(raw)
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "unit_id": int(unit),
            "first_dtime": str(ka[order[0]]),
            "last_dtime": str(ka[order[-1]]),
            "min": min(va),
            "max": max(va),
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")

    counts = sorted(r["value_count"] for r in rows_out)
    summary = {
        "member": args.member,
        "header": header,
        "stats": dict(stats),
        "kept_rows_by_target": dict(sorted(target_kept.items(), key=lambda kv: (-kv[1], kv[0]))),
        "units_seen_kept": len(keys),
        "units_skipped_below_min_rows": skipped_short,
        "units_skipped_degenerate": skipped_degenerate,
        "sample_count": len(rows_out),
        "total_values": sum(counts),
        "total_size_bytes": 4 * sum(counts),
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0,
        "max_values": counts[-1] if counts else 0,
        "global_min": min((r["min"] for r in rows_out), default=None),
        "global_max": max((r["max"] for r in rows_out), default=None),
    }
    stats_path.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1))
    if not rows_out:
        raise SystemExit("FATAL: no samples produced")
    return 0


if __name__ == "__main__":
    sys.exit(main())
