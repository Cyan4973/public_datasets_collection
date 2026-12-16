#!/usr/bin/env python3
"""Build one little-endian uint32 io_size sample per pinned 30-minute UTC window.

Input: the 60 windows fetched by download.sh (source bytes
[start-512, end+11) of block_traces_<k>.csv). The window body is
window[512:-11]; each row is split on ',' and column 3 (io_size) is kept in
native file order (reads and writes interleaved as recorded).
"""
import argparse
import array
import collections
import datetime
import hashlib
import json
import os
import sys

HEAD_GUARD = 512
TAIL_GUARD = 11
SERIES = "io_size_u32"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--windows-tsv", required=True)
    ap.add_argument("--max-drop-fraction", type=float, required=True)
    args = ap.parse_args()

    root = args.data_root
    win_dir = os.path.join(root, "downloads", args.dataset_id, "windows")
    out_dir = os.path.join(root, "samples", args.dataset_id, SERIES)
    index_dir = os.path.join(root, "index", args.dataset_id)
    filtered_dir = os.path.join(root, "filtered", args.dataset_id)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered_dir, exist_ok=True)
    for stale in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, stale))

    with open(args.windows_tsv, encoding="utf-8") as fh:
        table = [line.rstrip("\n").split("\t") for line in fh][1:]
    index_rows = []
    stats = {"windows": [], "rows_total": 0, "dropped_total": 0}
    for name, label, t_start, t_end, start, end, _etag in table:
        t_start, t_end, start, end = int(t_start), int(t_end), int(start), int(end)
        day = datetime.datetime.fromtimestamp(t_start, datetime.timezone.utc).strftime("%Y%m%d")
        stem = f"{name[:-4]}_{day}T{label}Z"
        with open(os.path.join(win_dir, stem + ".csvwin"), "rb") as fh:
            data = fh.read()
        if len(data) != end - start + HEAD_GUARD + TAIL_GUARD:
            sys.exit(f"FATAL: {stem}: window size mismatch")
        body = data[HEAD_GUARD:-TAIL_GUARD]
        if data[HEAD_GUARD - 1:HEAD_GUARD] != b"\n" or not body.endswith(b"\n"):
            sys.exit(f"FATAL: {stem}: window body is not line aligned")
        values = array.array("I")
        if values.itemsize != 4:
            sys.exit("FATAL: array('I') is not 4 bytes on this platform")
        rows = dropped = decreases = 0
        drop_reasons = collections.Counter()
        ops = collections.Counter()
        last_t = t_start
        for line in body[:-1].split(b"\n"):
            rows += 1
            f = line.split(b",")
            if len(f) != 11:
                dropped += 1
                drop_reasons["field_count"] += 1
                continue
            if not f[0].isdigit() or not t_start <= int(f[0]) < t_end:
                sys.exit(f"FATAL: {stem}: op_time {f[0]!r} outside the window")
            t = int(f[0])
            if t < last_t:
                decreases += 1
            last_t = t
            if not f[3].isdigit():
                dropped += 1
                drop_reasons["io_size_not_decimal"] += 1
                continue
            v = int(f[3])
            if v >= 1 << 32:
                dropped += 1
                drop_reasons["io_size_ge_2^32"] += 1
                continue
            values.append(v)
            ops[f[7].decode("ascii", "replace").split(".", 1)[0]] += 1
        if dropped > args.max_drop_fraction * rows:
            sys.exit(f"FATAL: {stem}: {dropped} dropped rows of {rows}")
        n = len(values)
        if n == 0:
            sys.exit(f"FATAL: {stem}: no values")
        out = array.array("I", values)
        if sys.byteorder != "little":
            out.byteswap()
        raw = out.tobytes()
        rel = f"samples/{args.dataset_id}/{SERIES}/{stem}.u32"
        with open(os.path.join(root, rel), "wb") as fh:
            fh.write(raw)
        tally = collections.Counter(values)
        mode_value, mode_count = tally.most_common(1)[0]
        index_rows.append({
            "dataset_id": args.dataset_id,
            "series_id": SERIES,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "source_file": name,
            "source_byte_range": [start, end],
            "utc_window_start": t_start,
            "utc_window_end": t_end,
            "utc_date": day,
            "utc_window": label,
            "source_rows": rows,
            "dropped_rows": dropped,
            "op_time_decreases": decreases,
            "get_chunk_rows": ops.get("getChunkData", 0),
            "put_chunk_rows": ops.get("putChunk", 0),
            "other_op_rows": n - ops.get("getChunkData", 0) - ops.get("putChunk", 0),
            "min": min(values),
            "max": max(values),
            "distinct_values": len(tally),
            "mode_value": mode_value,
            "mode_count": mode_count,
            "mode_share": round(mode_count / n, 6),
            "values_over_65535": sum(c for v, c in tally.items() if v > 65535),
            "zero_values": tally.get(0, 0),
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
        stats["windows"].append({"sample": stem, "rows": rows, "dropped": dropped,
                                 "drop_reasons": dict(drop_reasons), "op_time_decreases": decreases,
                                 "ops": dict(ops)})
        stats["rows_total"] += rows
        stats["dropped_total"] += dropped
        print(f"{stem} values={n} dropped={dropped} distinct={len(tally)} mode={mode_value}x{mode_count} "
              f"share={mode_count / n:.3f} min={min(values)} max={max(values)}")

    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats["sample_count"] = len(index_rows)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    stats["value_count"] = sum(r["value_count"] for r in index_rows)
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(f"samples={stats['sample_count']} total_size_bytes={stats['total_size_bytes']} "
          f"values={stats['value_count']} dropped={stats['dropped_total']}")


if __name__ == "__main__":
    main()
