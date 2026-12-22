#!/usr/bin/env python3
"""Emit one int16 mains-current sample per TDHA session CSV (local files only)."""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdha_csv  # noqa: E402
from tdha_tool import read_tsv, safe_stem  # noqa: E402

DATASET_ID = "scidb_tdha_appliance_switching_mains_current_adc_i16"
SERIES_ID = "tdha_mains_current_adc_i16"
MIN_DISTINCT = 8
MAX_TOP_FRACTION = 0.8


def sign_stem(data_stem: str) -> str:
    base, number = data_stem.rsplit("_", 1)
    return f"{base}_sign_{number}"


def count_events(sign_path: str, first: str, last: str) -> tuple[int | None, int | None]:
    if not os.path.exists(sign_path):
        return None, None
    with open(sign_path, newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    if rows[0] != ["id", "Time", "event"]:
        raise SystemExit(f"FATAL: {sign_path} header {rows[0]}")
    times = [r[1] for r in rows[1:] if len(r) == 3]
    return sum(1 for t in times if first <= t <= last), len(times)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = p.parse_args()
    dl = os.path.join(args.data_root, "downloads", DATASET_ID)
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(args.data_root, "index", DATASET_ID)
    filtered_dir = os.path.join(args.data_root, "filtered", DATASET_ID)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered_dir, exist_ok=True)

    members = sorted(
        (m for m in read_tsv(os.path.join(args.recipe_dir, "members.tsv")) if m["kind"] == "data"),
        key=lambda m: (m["archive"], m["member"]),
    )
    rows, total_bytes, total_values = [], 0, 0
    for m in members:
        arch_stem = m["archive"][:-4]
        stem = safe_stem(m["member"])
        prefix_path = os.path.join(dl, "prefix", arch_stem, stem + ".prefix")
        payload = open(prefix_path, "rb").read()
        if len(payload) != tdha_csv.range_length(m["member"]):
            raise SystemExit(f"FATAL: {prefix_path} has {len(payload)} bytes")
        res = tdha_csv.decode_prefix(payload, m["member"], int(m["method"]), int(m["compressed_size"]))
        values = res.values
        counts = collections.Counter(values)
        top_value, top_count = counts.most_common(1)[0]
        lo, hi = min(values), max(values)
        if lo == hi or len(counts) < MIN_DISTINCT or top_count / len(values) >= MAX_TOP_FRACTION:
            raise SystemExit(
                f"FATAL: {m['member']} degenerate: range {lo}..{hi}, {len(counts)} distinct, "
                f"top value {top_value} at {top_count / len(values):.1%}"
            )
        blob = tdha_csv.little_endian_bytes(values)
        name = f"{arch_stem}__{stem}.bin"
        tmp = os.path.join(out_dir, name + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(blob)
        os.replace(tmp, os.path.join(out_dir, name))
        in_window, total_events = count_events(
            os.path.join(dl, "signs", arch_stem, sign_stem(stem) + ".csv"), res.recv_time_first, res.recv_time_last
        )
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(blob),
            "value_count": len(values),
            "sha256": hashlib.sha256(blob).hexdigest(),
            "min": lo,
            "max": hi,
            "distinct_values": len(counts),
            "top_value_fraction": round(top_count / len(values), 6),
            "archive": m["archive"],
            "member": m["member"],
            "member_crc32": m["crc32"],
            "member_compressed_size": int(m["compressed_size"]),
            "member_uncompressed_size": int(m["uncompressed_size"]),
            "prefix_compressed_bytes": tdha_csv.PREFIX_BYTES,
            "decoded_text_bytes": res.decoded_text_bytes,
            "current_cycles": res.cycles_current,
            "voltage_cycles_dropped": res.cycles_voltage,
            "cycle_index_breaks": res.cycle_index_breaks,
            "recv_time_first": res.recv_time_first,
            "recv_time_last": res.recv_time_last,
            "switch_events_in_window": in_window,
            "switch_events_in_member": total_events,
        }
        rows.append(row)
        total_bytes += len(blob)
        total_values += len(values)
        print(
            f"{name}: cycles={res.cycles_current} values={len(values)} range={lo}..{hi} "
            f"distinct={len(counts)} breaks={res.cycle_index_breaks} events_in_window={in_window}",
            flush=True,
        )
    index_path = os.path.join(index_dir, "samples.jsonl")
    with open(index_path + ".tmp", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path + ".tmp", index_path)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": total_bytes,
        "total_values": total_values,
        "prefix_compressed_bytes": tdha_csv.PREFIX_BYTES,
        "min_value": min(r["min"] for r in rows),
        "max_value": max(r["max"] for r in rows),
        "values_per_sample_min": min(r["value_count"] for r in rows),
        "values_per_sample_max": max(r["value_count"] for r in rows),
        "values_per_sample_median": sorted(r["value_count"] for r in rows)[len(rows) // 2],
        "cycle_index_breaks_total": sum(r["cycle_index_breaks"] for r in rows),
        "switch_events_in_windows_total": sum(r["switch_events_in_window"] or 0 for r in rows),
    }
    with open(os.path.join(filtered_dir, "build_summary.json"), "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
