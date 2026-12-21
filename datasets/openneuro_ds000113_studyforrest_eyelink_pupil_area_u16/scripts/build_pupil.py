#!/usr/bin/env python3
"""Build the studyforrest in-scanner EyeLink pupil-area uint16 samples (local files only).

For every pinned ses-movie run: re-check size/MD5/SHA-256 against the
download inventory, gunzip, split each row 'x<TAB>y<TAB>pupil_dil<TAB>movieframe_idx',
parse column 3 (integer-valued float, e.g. '1246.0') as an exact integer in
0..65535 (fatal otherwise; never rounded) and write the whole column, in row
order, as one little-endian uint16 sample. 0 is the tracker's loss/blink code
(blank x/y) and is kept in place. Runs whose zero fraction is >= 0.80 are
tracking failures and are excluded (recorded in ingest_stats.json).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from eyegaze_common import (  # noqa: E402
    DATASET_ID,
    MIN_DISTINCT,
    MIN_ROWS,
    MIN_TRANSITION_FRACTION,
    NATURAL_RECORD_KIND,
    SERIES_ID,
    ZERO_FRACTION_LIMIT,
    file_digest,
    load_runs,
    local_name,
    parse_pupil_field,
    sample_stem,
)


def decode_run(raw: bytes, label: str) -> tuple[array, dict[str, int]]:
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    values = array("H")
    append = values.append
    blank_xy = blank_xy_nonzero = present_xy_zero = 0
    for i, line in enumerate(lines):
        fields = line.split(b"\t")
        if len(fields) != 4:
            raise SystemExit(f"{label}: row {i} has {len(fields)} fields")
        p = fields[2]
        if p.endswith(b".0") and p[:-2].isdigit() and len(p) <= 7:
            v = int(p[:-2])
            if v > 65535:
                raise SystemExit(f"{label}: row {i} pupil value {v} outside 0..65535")
        else:
            v = parse_pupil_field(p, f"{label}:{i}")
        append(v)
        if fields[0] == b"" or fields[1] == b"":
            blank_xy += 1
            if v:
                blank_xy_nonzero += 1
        elif not v:
            present_xy_zero += 1
    return values, {
        "rows": len(lines),
        "blank_xy_rows": blank_xy,
        "blank_xy_nonzero_pupil_rows": blank_xy_nonzero,
        "present_xy_zero_pupil_rows": present_xy_zero,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--recipe-dir", type=Path, required=True)
    args = parser.parse_args()
    data_root = args.data_root.resolve()
    download_dir = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    series_dir = samples_root / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"

    inventory = json.loads((download_dir / "download_inventory.json").read_text(encoding="utf-8"))
    inv = {r["key"]: r for r in inventory["records"]}
    runs = load_runs(args.recipe_dir)

    if samples_root.exists():
        for stale in samples_root.rglob("*.bin"):
            stale.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    index_rows = []
    decisions = []
    for row in runs:
        rec = inv.get(row["key"])
        if rec is None:
            raise SystemExit(f"{row['key']} missing from download inventory")
        path = download_dir / rec["local_path"]
        if path.stat().st_size != int(row["size"]) or file_digest(path, "md5") != row["etag"]:
            raise SystemExit(f"{path.name}: size/md5 differs from runs.tsv pin")
        if file_digest(path, "sha256") != rec["sha256"]:
            raise SystemExit(f"{path.name}: sha256 differs from download inventory")
        label = local_name(row)
        values, counts = decode_run(gzip.decompress(path.read_bytes()), label)
        n = len(values)
        if n < MIN_ROWS:
            raise SystemExit(f"{label}: only {n} rows")
        zeros = values.count(0)
        zero_fraction = zeros / n
        decision = {
            "subject": row["subject"],
            "run": int(row["run"]),
            "source_key": row["key"],
            "value_count": n,
            "zero_count": zeros,
            "zero_fraction": round(zero_fraction, 6),
            **counts,
        }
        if zero_fraction >= ZERO_FRACTION_LIMIT:
            decision["kept"] = False
            decision["reason"] = f"tracking failure: zero fraction {zero_fraction:.4f} >= {ZERO_FRACTION_LIMIT}"
            decisions.append(decision)
            print(f"exclude {label}: {decision['reason']}")
            continue
        nonzero = [v for v in values if v]
        distinct = len(set(values))
        transitions = sum(1 for a, b in zip(values, values[1:]) if a != b)
        if distinct < MIN_DISTINCT or transitions < MIN_TRANSITION_FRACTION * n or min(values) == max(values):
            raise SystemExit(f"{label}: degenerate pupil trace (distinct={distinct} transitions={transitions})")
        out = array("H", values)
        if sys.byteorder != "little":
            out.byteswap()
        payload = out.tobytes()
        sample_path = series_dir / f"{sample_stem(row)}.bin"
        sample_path.write_bytes(payload)
        decision["kept"] = True
        decisions.append(decision)
        index_rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(sample_path.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": n,
                "natural_record_kind": NATURAL_RECORD_KIND,
                "subject": row["subject"],
                "run": int(row["run"]),
                "sampling_rate_hz": 1000,
                "source_key": row["key"],
                "source_md5": row["etag"],
                "source_sha256": rec["sha256"],
                "sample_sha256": hashlib.sha256(payload).hexdigest(),
                "min": min(values),
                "max": max(values),
                "nonzero_min": min(nonzero),
                "distinct_values": distinct,
                "zero_count": zeros,
                "zero_fraction": round(zero_fraction, 6),
                "transitions": transitions,
                **counts,
            }
        )
        print(f"kept {label}: n={n} zero_fraction={zero_fraction:.4f} range={min(nonzero)}..{max(values)} distinct={distinct}")

    if not index_rows:
        raise SystemExit("no runs kept")
    with index_path.open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_zeros = sum(r["zero_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "runs_pinned": len(runs),
        "runs_kept": len(index_rows),
        "runs_excluded": len(runs) - len(index_rows),
        "subjects_kept": sorted({r["subject"] for r in index_rows}),
        "total_values": total_values,
        "total_bytes": 2 * total_values,
        "overall_zero_fraction": round(total_zeros / total_values, 6),
        "zero_fraction_limit": ZERO_FRACTION_LIMIT,
        "runs": decisions,
    }
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(
        f"build summary: kept={len(index_rows)}/{len(runs)} values={total_values} bytes={2 * total_values} "
        f"overall_zero_fraction={stats['overall_zero_fraction']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
