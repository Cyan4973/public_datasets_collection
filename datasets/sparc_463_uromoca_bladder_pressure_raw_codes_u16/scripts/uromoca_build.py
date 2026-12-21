"""Build uint16 UroMOCA raw pressure-code samples from the local SPARC 463 CSVs.

One sample per receiver CSV: the 'UroMOCA Pressure' column (located by exact
header name; for the single headerless 2022 file, field 1 after a layout
proof), in row order, leading and trailing 0 (receiver-not-connected) runs
trimmed, interior values kept exactly as recorded, packed as little-endian
uint16. Never concatenates files.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import os
import re
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import uromoca_common as C  # noqa: E402

INT_RE = re.compile(r"^[0-9]+$")


def parse_file(path: str, layout: str) -> dict:
    with open(path, newline="", encoding="latin-1") as handle:
        rows = list(csv.reader(handle))
    if layout == "headerless_uromoca5_2022":
        header = None
        width = 5
        col = 1
        data = rows
    else:
        header = rows[0]
        if header.count(C.PRESSURE_HEADER) != 1:
            raise SystemExit(f"{path}: exact column {C.PRESSURE_HEADER!r} not found exactly once in {header}")
        col = header.index(C.PRESSURE_HEADER)
        width = len(header)
        data = rows[1:]
    values = []
    malformed = 0
    blank = 0
    identity_ok = 0
    identity_rows = 0
    for row in data:
        if not row or all(not f.strip() for f in row):
            blank += 1
            continue
        if len(row) != width or not INT_RE.match(row[col].strip()):
            malformed += 1
            continue
        value = int(row[col].strip())
        if not 0 <= value <= 65535:
            raise SystemExit(f"{path}: pressure code {value} outside uint16")
        values.append(value)
        if header is None:
            identity_rows += 1
            try:
                calib = float(row[2])
            except ValueError:
                continue
            expected = C.HEADERLESS_CALIB_SLOPE * value + C.HEADERLESS_CALIB_OFFSET
            if abs(calib - expected) < C.HEADERLESS_CALIB_TOL:
                identity_ok += 1
    if malformed > C.MAX_MALFORMED_ROWS_PER_FILE:
        raise SystemExit(f"{path}: {malformed} malformed rows (> {C.MAX_MALFORMED_ROWS_PER_FILE})")
    result = {"values": values, "malformed_rows": malformed, "blank_rows": blank, "data_rows": len(data), "column_index": col}
    if header is None:
        frac = identity_ok / identity_rows if identity_rows else 0.0
        if frac < C.HEADERLESS_MIN_IDENTITY_FRACTION:
            raise SystemExit(f"{path}: headerless layout proof failed, calib identity on {frac:.4f} of rows")
        result["headerless_calib_identity_fraction"] = round(frac, 6)
    return result


def trim_zeros(values: list[int]) -> tuple[list[int], int, int]:
    start = 0
    while start < len(values) and values[start] == 0:
        start += 1
    end = len(values)
    while end > start and values[end - 1] == 0:
        end -= 1
    return values[start:end], start, len(values) - end


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    args = parser.parse_args()
    root = args.data_root
    download_dir = os.path.join(root, "downloads", C.DATASET_ID)
    sample_dir = os.path.join(root, "samples", C.DATASET_ID, C.SERIES_ID)
    index_dir = os.path.join(root, "index", C.DATASET_ID)
    filtered_dir = os.path.join(root, "filtered", C.DATASET_ID)
    for d in (sample_dir, index_dir):
        if os.path.isdir(d):
            shutil.rmtree(d)
    os.makedirs(sample_dir)
    os.makedirs(index_dir)
    os.makedirs(filtered_dir, exist_ok=True)

    index_rows = []
    dropped = []
    seen = {}
    for row in C.read_inventory():
        key = row["key"]
        path = os.path.join(download_dir, "primary", key)
        if os.path.getsize(path) != row["size_bytes"]:
            raise SystemExit(f"{key}: size changed; re-run download.sh")
        parsed = parse_file(path, row["layout"])
        raw = parsed["values"]
        kept, lead, trail = trim_zeros(raw)
        info = {"key": key, "layout": row["layout"], "rows_parsed": len(raw), "leading_zeros_trimmed": lead,
                "trailing_zeros_trimmed": trail, "malformed_rows": parsed["malformed_rows"]}
        if len(kept) < C.MIN_VALUES:
            dropped.append({**info, "reason": f"fewer than {C.MIN_VALUES} values after trimming", "value_count": len(kept)})
            continue
        counts = collections.Counter(kept)
        modal_value, modal_n = counts.most_common(1)[0]
        if modal_n / len(kept) >= C.MAX_MODAL_FRACTION:
            dropped.append({**info, "reason": f"modal value {modal_value} covers >= {C.MAX_MODAL_FRACTION:.0%}", "value_count": len(kept)})
            continue
        payload = struct.pack(f"<{len(kept)}H", *kept)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen:
            raise SystemExit(f"{key}: duplicate sample of {seen[digest]}")
        seen[digest] = key
        name = C.sample_name(key)
        with open(os.path.join(sample_dir, name), "wb") as handle:
            handle.write(payload)
        nonzero = [v for v in kept if v]
        deltas = sum(1 for a, b in zip(kept, kept[1:]) if a != b)
        index_rows.append({
            "dataset_id": C.DATASET_ID,
            "series_id": C.SERIES_ID,
            "sample_path": os.path.join("samples", C.DATASET_ID, C.SERIES_ID, name),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(kept),
            "role": "primary",
            "source_key": "463/files/primary/" + key,
            "source_s3_version": row["s3_version"],
            "subject": key.split("/", 1)[0][4:],
            "layout": row["layout"],
            "source_column_index": parsed["column_index"],
            "rows_parsed": len(raw),
            "malformed_rows_dropped": parsed["malformed_rows"],
            "leading_zeros_trimmed": lead,
            "trailing_zeros_trimmed": trail,
            "interior_zero_count": len(kept) - len(nonzero),
            "min": min(kept),
            "max": max(kept),
            "nonzero_min": min(nonzero),
            "distinct_values": len(counts),
            "modal_value": modal_value,
            "modal_fraction": round(modal_n / len(kept), 6),
            "change_fraction": round(deltas / (len(kept) - 1), 6),
            "sha256": digest,
            **({"headerless_calib_identity_fraction": parsed["headerless_calib_identity_fraction"]}
               if "headerless_calib_identity_fraction" in parsed else {}),
        })
        print(f"{name}: {len(kept)} values (trim {lead}/{trail}, interior zeros {len(kept) - len(nonzero)}, "
              f"range {min(kept)}..{max(kept)}, modal {modal_n / len(kept):.3f})")

    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as handle:
        for r in index_rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": C.DATASET_ID,
        "files_considered": len(C.read_inventory()),
        "sample_count": len(index_rows),
        "value_count": sum(r["value_count"] for r in index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "interior_zero_count": sum(r["interior_zero_count"] for r in index_rows),
        "subjects": dict(collections.Counter(r["subject"] for r in index_rows)),
        "layouts": dict(collections.Counter(r["layout"] for r in index_rows)),
        "dropped": dropped,
    }
    with open(os.path.join(filtered_dir, "build_stats.json"), "w", encoding="utf-8") as handle:
        json.dump(stats, handle, indent=1)
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped"}))
    for d in dropped:
        print("dropped:", d)
    if not index_rows:
        raise SystemExit("no samples built")
    return 0


if __name__ == "__main__":
    sys.exit(main())
