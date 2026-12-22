"""Build samples for nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32 from local files only.

Usage: build_qms.py <sources.tsv> <data_dir>

One little-endian uint32 sample per SAM solid-sample pyrolysis experiment
(rawqmsx product): the PULSE COUNTER column of every record in file order,
unchanged. Dead runs are dropped whole by the fixed rule in samqms.quality.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import samqms  # noqa: E402


def main() -> int:
    sources, data_dir = Path(sys.argv[1]), Path(sys.argv[2])
    did, sid = samqms.DATASET_ID, samqms.SERIES_ID
    ddir = data_dir / "downloads" / did
    sdir = data_dir / "samples" / did
    idir = data_dir / "index" / did
    fdir = data_dir / "filtered" / did
    for d in (sdir, idir):
        if d.exists():
            shutil.rmtree(d)
    for d in (sdir / sid, idir, fdir):
        d.mkdir(parents=True, exist_ok=True)

    rows = samqms.read_sources(sources)
    index_rows, dropped, duplicates = [], [], []
    first_by_hash: dict[str, str] = {}
    for r in rows:
        tab, lbl = samqms.local_paths(ddir, r)
        lraw = lbl.read_bytes()
        if hashlib.sha256(lraw).hexdigest() != r["lbl_sha256"]:
            raise SystemExit(f"{r['file_stem']}: label differs from pin")
        meta = samqms.check_label(lraw, r)
        raw = tab.read_bytes()
        pulse, info = samqms.parse_table(raw, int(r["file_records"]))
        del raw
        ok, stats = samqms.quality(pulse)
        if not ok:
            dropped.append({"product": r["product"], "sol": int(r["sol"]), "reason": "dead_run_rule",
                            "value_count": len(pulse), **stats, "dac_id_counts": info["dac_id_counts"]})
            print(f"dropped {r['product']}: zero_fraction={stats['zero_fraction']} distinct={stats['distinct']}")
            continue
        payload = samqms.to_le_u32(pulse)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in first_by_hash:
            duplicates.append({"product": r["product"], "duplicate_of": first_by_hash[digest]})
            continue
        first_by_hash[digest] = r["product"]
        rel = Path("samples") / did / sid / f"{r['product']}.bin"
        (data_dir / rel).write_bytes(payload)
        index_rows.append({
            "dataset_id": did,
            "series_id": sid,
            "sample_path": rel.as_posix(),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(pulse),
            "sha256": digest,
            "source_lidvid": f"{samqms.LID_PREFIX}{r['product']}::{r['version_id']}",
            "source_file": f"{r['file_stem']}.tab",
            "source_field": "PULSE COUNTER",
            "sam_experiment_id": int(r["eid"]),
            "sam_experiment_mode": "spyr",
            "sam_experiment_description": meta["sam_experiment_description"],
            "sol": int(r["sol"]),
            "start_time": meta["start_time"],
            "stop_time": meta["stop_time"],
            **info,
            **stats,
        })

    if duplicates:
        raise SystemExit(f"unexpected duplicate payloads: {duplicates}")
    with open(idir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    values = sorted(r["value_count"] for r in index_rows)
    zf = sorted(r["zero_fraction"] for r in index_rows)
    total_values = sum(values)
    summary = {
        "dataset_id": did,
        "series_id": sid,
        "products_pinned": len(rows),
        "runs_dropped_dead_run_rule": dropped,
        "samples": len(index_rows),
        "values": total_values,
        "bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "median_values": values[len(values) // 2] if values else 0,
        "min": min((r["min"] for r in index_rows), default=None),
        "max": max((r["max"] for r in index_rows), default=None),
        "median_zero_fraction": zf[len(zf) // 2] if zf else None,
        "overall_zero_fraction": round(sum(r["zero_count"] for r in index_rows) / total_values, 6) if total_values else None,
        "overall_gt_65535_fraction": round(sum(r["gt_65535_count"] for r in index_rows) / total_values, 6) if total_values else None,
        "samples_with_values_gt_65535": sum(1 for r in index_rows if r["gt_65535_count"] > 0),
        "sol_range": [min((r["sol"] for r in index_rows), default=None), max((r["sol"] for r in index_rows), default=None)],
    }
    (fdir / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"samples={summary['samples']} values={summary['values']} bytes={summary['bytes']} "
          f"median_values={summary['median_values']} range={summary['min']}..{summary['max']} "
          f"dropped={len(dropped)} median_zero_fraction={summary['median_zero_fraction']} "
          f"overall_gt_65535_fraction={summary['overall_gt_65535_fraction']}")
    if not index_rows:
        raise SystemExit("no samples")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
