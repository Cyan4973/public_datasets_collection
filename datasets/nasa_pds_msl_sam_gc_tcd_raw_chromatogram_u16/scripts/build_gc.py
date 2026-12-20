"""Build samples for nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16 from local files only.

Usage: build_gc.py <sources.tsv> <data_dir>

One little-endian uint16 sample per GC run (gc__rawxxxx product): the GC1
(gain-1 TCD) column of every record in file order, unchanged.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import samgc  # noqa: E402


def main() -> int:
    sources, data_dir = Path(sys.argv[1]), Path(sys.argv[2])
    did, sid = samgc.DATASET_ID, samgc.SERIES_ID
    ddir = data_dir / "downloads" / did
    sdir = data_dir / "samples" / did
    idir = data_dir / "index" / did
    fdir = data_dir / "filtered" / did
    for d in (sdir, idir):
        if d.exists():
            shutil.rmtree(d)
    for d in (sdir / sid, idir, fdir):
        d.mkdir(parents=True, exist_ok=True)

    rows = samgc.read_sources(sources)
    index_rows, dropped, not_fetched, duplicates = [], [], [], []
    first_by_hash: dict[str, str] = {}
    for r in rows:
        tab, lbl = samgc.local_paths(ddir, r)
        lraw = lbl.read_bytes()
        if hashlib.sha256(lraw).hexdigest() != r["lbl_sha256"]:
            raise SystemExit(f"{r['file_stem']}: label differs from pin")
        meta = samgc.check_label(lraw, r)
        if r["fetch_tab"] != "1":
            not_fetched.append({"product": r["product"], "gc_column": r["gc_column"],
                                "gc_column_description": r["gc_column_description"]})
            continue
        raw = tab.read_bytes()
        gc1, times = samgc.parse_table(raw, int(r["file_records"]))
        ok, stats = samgc.quality(gc1)
        if not ok:
            dropped.append({"product": r["product"], "reason": "quality_rule", **stats})
            continue
        payload = samgc.to_le_u16(gc1)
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
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(gc1),
            "sha256": digest,
            "source_lidvid": f"{samgc.LID_PREFIX}{r['product']}::{r['version_id']}",
            "source_file": f"{r['file_stem']}.tab",
            "source_field": "GC1",
            "sam_experiment_id": int(r["eid"]),
            "sam_experiment_mode": r["mode"],
            "sam_experiment_description": meta["sam_experiment_description"],
            "gc_column": int(r["gc_column"]),
            "gc_column_description": r["gc_column_description"],
            "sol": int(r["sol"]),
            "start_time": meta["start_time"],
            "stop_time": meta["stop_time"],
            "first_sclk_time": times[0],
            "last_sclk_time": times[-1],
            "cadence_steps": samgc.cadence(times),
            **stats,
        })

    if duplicates:
        raise SystemExit(f"unexpected duplicate GC1 payloads: {duplicates}")
    with open(idir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    values = [r["value_count"] for r in index_rows]
    summary = {
        "dataset_id": did,
        "series_id": sid,
        "products_pinned": len(rows),
        "tables_not_fetched_no_tcd": not_fetched,
        "runs_dropped_quality_rule": dropped,
        "samples": len(index_rows),
        "values": sum(values),
        "bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "median_values": sorted(values)[len(values) // 2] if values else 0,
        "min": min((r["min"] for r in index_rows), default=None),
        "max": max((r["max"] for r in index_rows), default=None),
        "samples_by_gc_column": dict(Counter(str(r["gc_column"]) for r in index_rows)),
        "samples_by_mode": dict(Counter(r["sam_experiment_mode"] for r in index_rows)),
        "cadence_steps_total": dict(sum((Counter(r["cadence_steps"]) for r in index_rows), Counter())),
    }
    (fdir / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for d in dropped:
        print(f"dropped {d['product']}: dominant {d['dominant_value']} x{d['dominant_fraction']} distinct={d['distinct']}")
    print(f"samples={summary['samples']} values={summary['values']} bytes={summary['bytes']} "
          f"median_values={summary['median_values']} range={summary['min']}..{summary['max']} "
          f"not_fetched={len(not_fetched)} dropped={len(dropped)}")
    if not index_rows:
        raise SystemExit("no samples")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
