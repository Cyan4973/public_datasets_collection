#!/usr/bin/env python3
"""Independently re-derive every io_size window sample and check the outputs.

Separate code path from build_windows.py: the window body is located by
scanning the window file for the boundary rows (op_time crossing t_start),
not by fixed guard offsets; rows are parsed with csv.reader on decoded text;
values are packed with struct '<I'. Checks byte equality, index fields and
statistics, drop policy, non-degeneracy, stray files, floors and the
manifest totals.
"""
import argparse
import csv
import datetime
import hashlib
import io
import json
import os
import struct
import sys
import tomllib

SERIES = "io_size_u32"
EXPECTED_WINDOWS = 60
HEADER = ["op_time", "block_id", "block_id_size", "io_size", "io_offset", "user_name",
          "user_namespace", "op_name", "op_count", "host_name", "rs_shard_id"]


def fail(msg):
    sys.exit(f"VERIFY FAILED: {msg}")


def rederive(data, t_start, t_end, max_drop):
    """Return (values, rows, dropped) for the rows of [t_start, t_end)."""
    lines = data.decode("ascii").split("\n")
    # lines[0] is a (possibly partial) guard row; lines[-1] is the next row's
    # op_time prefix "<10 digits>,"
    if not lines[-1].endswith(",") or not lines[-1][:-1].isdigit() or int(lines[-1][:-1]) < t_end:
        fail("next-row guard missing or inside the window")
    full = lines[1:-1]
    first = None
    for i, line in enumerate(full[:16]):
        if int(line.split(",", 1)[0]) >= t_start:
            first = i
            break
    if first is None:
        fail("window start not found within the head guard")
    if first == 0:
        fail("no full earlier row (op_time < window start) before the window")
    values = []
    rows = dropped = 0
    for rec in csv.reader(io.StringIO("\n".join(full[first:]) + "\n")):
        rows += 1
        if len(rec) != len(HEADER):
            dropped += 1
            continue
        t = int(rec[0])
        if not t_start <= t < t_end:
            fail(f"op_time {t} outside window [{t_start}, {t_end})")
        s = rec[3]
        if not s or not all("0" <= ch <= "9" for ch in s):
            dropped += 1
            continue
        v = int(s)
        if v > 0xFFFFFFFF:
            dropped += 1
            continue
        values.append(v)
    if dropped > max_drop * rows:
        fail(f"{dropped} dropped rows of {rows}")
    return values, rows, dropped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--windows-tsv", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--max-drop-fraction", type=float, required=True)
    ap.add_argument("--max-mode-share", type=float, required=True)
    ap.add_argument("--min-distinct", type=int, required=True)
    ap.add_argument("--expected-windows", type=int, default=EXPECTED_WINDOWS)
    args = ap.parse_args()
    root = args.data_root
    did = args.dataset_id

    with open(args.windows_tsv, encoding="utf-8") as fh:
        table = list(csv.DictReader(fh, delimiter="\t"))
    if len(table) != args.expected_windows:
        fail(f"expected {args.expected_windows} pinned windows, found {len(table)}")

    with open(os.path.join(root, "index", did, "samples.jsonl"), encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    by_path = {row["sample_path"]: row for row in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")

    expected_paths = set()
    total_bytes = total_values = 0
    for entry in table:
        name, label = entry["file"], entry["window_utc"]
        t_start, t_end = int(entry["t_start"]), int(entry["t_end"])
        if t_end - t_start != 1800 or t_start % 1800:
            fail(f"window {name} {label} is not a clock-aligned 30-minute span")
        start, end = int(entry["start_byte"]), int(entry["end_byte"])
        when = datetime.datetime.fromtimestamp(t_start, datetime.timezone.utc)
        day = when.strftime("%Y%m%d")
        if label != when.strftime("%H%M"):
            fail(f"window label mismatch {name} {label}")
        stem = name.replace(".csv", "") + f"_{day}T{label}Z"
        win = os.path.join(root, "downloads", did, "windows", stem + ".csvwin")
        with open(win, "rb") as fh:
            data = fh.read()
        if len(data) != end - start + 523:
            fail(f"{stem}: window size {len(data)}")
        values, rows, dropped = rederive(data, t_start, t_end, args.max_drop_fraction)
        if len(values) < 1000:
            fail(f"{stem}: fewer than 1,000 values")
        raw = struct.pack(f"<{len(values)}I", *values)
        rel = f"samples/{did}/{SERIES}/{stem}.u32"
        expected_paths.add(rel)
        with open(os.path.join(root, rel), "rb") as fh:
            got = fh.read()
        if got != raw:
            fail(f"{stem}: sample bytes differ from re-derivation")
        row = by_path.get(rel)
        if row is None:
            fail(f"{rel} missing from index")
        tally = {}
        for v in values:
            tally[v] = tally.get(v, 0) + 1
        mode_count = max(tally.values())
        want = {
            "dataset_id": did, "series_id": SERIES, "numeric_kind": "uint", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(raw),
            "value_count": len(values), "source_rows": rows, "dropped_rows": dropped,
            "source_file": name, "utc_date": day, "utc_window": label,
            "utc_window_start": t_start, "utc_window_end": t_end,
            "source_byte_range": [start, end],
            "min": min(values), "max": max(values), "distinct_values": len(tally),
            "mode_count": mode_count, "mode_share": round(mode_count / len(values), 6),
            "values_over_65535": sum(c for v, c in tally.items() if v > 65535),
            "zero_values": tally.get(0, 0), "sha256": hashlib.sha256(raw).hexdigest(),
        }
        for key, value in want.items():
            if row.get(key) != value:
                fail(f"{stem}: index {key}={row.get(key)!r} expected {value!r}")
        if tally.get(row.get("mode_value")) != mode_count:
            fail(f"{stem}: index mode_value is not a mode")
        if len(tally) < args.min_distinct:
            fail(f"{stem}: only {len(tally)} distinct values (degenerate)")
        if mode_count / len(values) >= args.max_mode_share:
            fail(f"{stem}: mode share {mode_count / len(values):.3f} (degenerate)")
        if want["values_over_65535"] == 0:
            fail(f"{stem}: no value above 65535 (would not need 32 bits)")
        total_bytes += len(raw)
        total_values += len(values)
        print(f"ok {stem} values={len(values)} distinct={len(tally)} mode_share={mode_count / len(values):.3f}")

    if set(by_path) != expected_paths:
        fail(f"index/sample set mismatch: {sorted(set(by_path) ^ expected_paths)[:5]}")
    on_disk = {f"samples/{did}/{SERIES}/{f}" for f in os.listdir(os.path.join(root, "samples", did, SERIES))}
    if on_disk != expected_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")
    others = set(os.listdir(os.path.join(root, "samples", did))) - {SERIES}
    if others:
        fail(f"unexpected series directories {sorted(others)}")
    if total_values < 10000 or total_bytes < 100000:
        fail("below repository floor")

    with open(args.manifest, "rb") as fh:
        manifest = tomllib.load(fh)
    series = [s for s in manifest["series"] if s["id"] == SERIES]
    if len(series) != 1 or series[0].get("role") != "primary":
        fail("manifest must declare exactly one primary io_size_u32 series")
    if series[0]["sample_count"] != len(expected_paths) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != "
             f"realized {len(expected_paths)}/{total_bytes}")
    print(f"verify_ok samples={len(expected_paths)} total_size_bytes={total_bytes} values={total_values}")


if __name__ == "__main__":
    main()
