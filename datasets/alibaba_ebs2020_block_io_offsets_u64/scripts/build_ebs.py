#!/usr/bin/env python3
"""Build per-virtual-disk uint64 request-offset samples from the pinned prefix
of the Alibaba EBS 2020 block I/O trace (cacheMon S3 mirror, zstd CSV).

Row format (alibaba/block-traces README): device_id,opcode,offset,length,timestamp
  device_id uint32 (0..999), opcode R|W, offset uint64 bytes, length uint32 bytes,
  timestamp uint64 microseconds since the Unix epoch.

The downloaded file is a byte prefix of one huge zstd frame, so `zstd -dc`
ends with a "premature end" error; only that error is accepted and the final
partial line is dropped. The kept window is [T0, T0 + M minutes) where T0 is
2020-01-01 00:00:00 UTC+8 and M is the number of whole minutes completely
covered by the decoded rows. One sample per device_id: its offsets in arrival
(file) order, reads and writes interleaved (one address space).
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

T0_US = 1577808000000000          # 2020-01-01T00:00:00+08:00
MINUTE_US = 60_000_000
MAX_REJECT_FRACTION = 1e-4
MAX_PRIMARY_BYTES = 1_000_000_000
ROW_RE = re.compile(rb"(\d{1,3}),([RW]),(\d{1,20}),(\d{1,10}),(\d{16})")
CHUNK = 1 << 24


def decode_lines(prefix: Path, text_hash):
    """Yield complete decoded lines (bytes, without newline) of a truncated zstd stream.

    Returns via StopIteration value: dict with decoder outcome.
    """
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(["zstd", "-dc", "--", str(prefix)], stdout=subprocess.PIPE, stderr=err)
        assert proc.stdout is not None
        tail = b""
        complete_bytes = 0
        while True:
            chunk = proc.stdout.read(CHUNK)
            if not chunk:
                break
            data = tail + chunk
            cut = data.rfind(b"\n")
            if cut < 0:
                tail = data
                continue
            body = data[: cut + 1]
            tail = data[cut + 1:]
            text_hash.update(body)
            complete_bytes += len(body)
            yield body[:-1].split(b"\n")
        rc = proc.wait()
        err.seek(0)
        stderr = err.read().decode("utf-8", "replace").strip()
    if rc != 0 and "premature end" not in stderr.lower():
        raise SystemExit(f"FATAL: zstd failed with an unexpected error rc={rc}: {stderr[:500]}")
    return {"zstd_rc": rc, "zstd_stderr": stderr[:500], "decoded_complete_bytes": complete_bytes,
            "dropped_partial_tail_bytes": len(tail)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", required=True, type=Path)
    ap.add_argument("--samples-dir", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--series-id", required=True)
    ap.add_argument("--min-device-offsets", type=int, default=1000)
    ap.add_argument("--min-window-minutes", type=int, default=30)
    args = ap.parse_args()

    if not args.prefix.is_file():
        raise SystemExit(f"FATAL: missing prefix {args.prefix}; run download.sh first")

    offsets: list[array.array] = [array.array("Q") for _ in range(1000)]
    reads = [0] * 1000
    snapshots: dict[int, tuple[list[int], list[int]]] = {}
    cur_minute = -1
    first_ts = last_ts = None
    rows = rejected = 0
    reject_examples: list[str] = []
    text_hash = hashlib.sha256()

    gen = decode_lines(args.prefix, text_hash)
    outcome: dict = {}
    match = ROW_RE.fullmatch
    while True:
        try:
            lines = next(gen)
        except StopIteration as stop:
            outcome = stop.value
            break
        for line in lines:
            rows += 1
            m = match(line)
            if m is None:
                rejected += 1
                if len(reject_examples) < 5:
                    reject_examples.append(line[:120].decode("ascii", "replace"))
                continue
            dev = int(m.group(1))
            off = int(m.group(3))
            ts = int(m.group(5))
            if dev > 999 or off >= 1 << 64 or int(m.group(4)) == 0:
                rejected += 1
                if len(reject_examples) < 5:
                    reject_examples.append(line[:120].decode("ascii", "replace"))
                continue
            if first_ts is None:
                first_ts = ts
                if not (T0_US <= ts < T0_US + 1_000_000):
                    raise SystemExit(f"FATAL: first timestamp {ts} is not within 1 s of T0 {T0_US}")
            elif ts < last_ts:
                raise SystemExit(f"FATAL: non-monotone timestamp at row {rows}: {ts} < {last_ts}")
            last_ts = ts
            minute = (ts - T0_US) // MINUTE_US
            if minute != cur_minute:
                # Snapshot per-device counts at the first row of each new minute.
                snapshots[minute] = ([len(a) for a in offsets], list(reads))
                cur_minute = minute
            offsets[dev].append(off)
            if m.group(2) == b"R":
                reads[dev] += 1

    if first_ts is None:
        raise SystemExit("FATAL: no parseable rows decoded")
    if rejected > rows * MAX_REJECT_FRACTION:
        raise SystemExit(f"FATAL: too many malformed rows {rejected}/{rows}: {reject_examples}")
    window_minutes = (last_ts - T0_US) // MINUTE_US
    if window_minutes < args.min_window_minutes:
        raise SystemExit(f"FATAL: only {window_minutes} whole minutes decoded (< {args.min_window_minutes})")
    if window_minutes not in snapshots:
        raise SystemExit("FATAL: internal error, missing minute snapshot")
    counts, read_counts = snapshots[window_minutes]
    window_end_us = T0_US + window_minutes * MINUTE_US
    rows_in_window = sum(counts)

    series_dir = args.samples_dir / args.series_id
    if series_dir.exists():
        shutil.rmtree(series_dir)
    series_dir.mkdir(parents=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)

    index_rows = []
    devices_seen = dropped_floor = dropped_constant = 0
    unaligned_512 = unaligned_4096 = 0
    big = sys.byteorder == "big"
    for dev in range(1000):
        n = counts[dev]
        if n == 0:
            continue
        devices_seen += 1
        if n < args.min_device_offsets:
            dropped_floor += 1
            continue
        arr = offsets[dev][:n]
        distinct = len(set(arr))
        if distinct < 2:
            dropped_constant += 1
            continue
        u512 = sum(1 for v in arr if v & 511)
        u4096 = sum(1 for v in arr if v & 4095)
        unaligned_512 += u512
        unaligned_4096 += u4096
        out = arr
        if big:
            out = array.array("Q", arr)
            out.byteswap()
        raw = out.tobytes()
        path = series_dir / f"device_{dev:03d}.bin"
        path.write_bytes(raw)
        index_rows.append({
            "dataset_id": args.dataset_id,
            "series_id": args.series_id,
            "sample_path": os.path.relpath(path, args.data_root),
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "device_id": dev,
            "read_count": read_counts[dev],
            "write_count": n - read_counts[dev],
            "distinct_offsets": distinct,
            "offsets_not_4096_aligned": u4096,
            "offsets_not_512_aligned": u512,
            "min": min(arr),
            "max": max(arr),
            "window_start_us": T0_US,
            "window_end_us": window_end_us,
            "sha256": hashlib.sha256(raw).hexdigest(),
        })

    if not index_rows:
        raise SystemExit("FATAL: no device passed the floor")
    values = [r["value_count"] for r in index_rows]
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"FATAL: primary bytes {total_bytes} exceed cap")
    with args.index.open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")

    h = hashlib.sha256()
    with args.prefix.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 22), b""):
            h.update(block)
    stats = {
        "dataset_id": args.dataset_id,
        "series_id": args.series_id,
        "prefix_bytes": args.prefix.stat().st_size,
        "prefix_sha256": h.hexdigest(),
        **outcome,
        "decoded_complete_lines": rows,
        "decoded_complete_text_sha256": text_hash.hexdigest(),
        "rejected_rows": rejected,
        "reject_examples": reject_examples,
        "first_timestamp_us": first_ts,
        "last_complete_timestamp_us": last_ts,
        "window_start_us": T0_US,
        "window_end_us": window_end_us,
        "window_minutes": window_minutes,
        "rows_in_window": rows_in_window,
        "rows_after_window_dropped": rows - rejected - rows_in_window,
        "devices_seen_in_window": devices_seen,
        "devices_kept": len(index_rows),
        "devices_dropped_below_floor": dropped_floor,
        "devices_dropped_constant": dropped_constant,
        "min_device_offsets": args.min_device_offsets,
        "kept_values": sum(values),
        "kept_reads": sum(r["read_count"] for r in index_rows),
        "kept_writes": sum(r["write_count"] for r in index_rows),
        "kept_offsets_not_4096_aligned": unaligned_4096,
        "kept_offsets_not_512_aligned": unaligned_512,
        "total_primary_bytes": total_bytes,
        "median_values": statistics.median(values),
        "min_values": min(values),
        "max_values": max(values),
        "global_min_offset": min(r["min"] for r in index_rows),
        "global_max_offset": max(r["max"] for r in index_rows),
    }
    args.stats.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "reject_examples"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
