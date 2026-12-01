"""Build samples for nasa_pds_msl_sam_tls_laser_scans_i16 from local files only.

Usage: build_tls.py <sources.tsv> <data_dir>
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tls  # noqa: E402


def main() -> int:
    sources, data_dir = Path(sys.argv[1]), Path(sys.argv[2])
    did = tls.DATASET_ID
    ddir = data_dir / "downloads" / did
    sdir = data_dir / "samples" / did
    idir = data_dir / "index" / did
    fdir = data_dir / "filtered" / did
    for d in (sdir, idir):
        if d.exists():
            shutil.rmtree(d)
    for d in (sdir, idir, fdir):
        d.mkdir(parents=True, exist_ok=True)

    rows = tls.read_sources(sources)
    index_rows = []
    content_rejects, dropped, duplicates = [], [], []
    first_by_hash: dict[str, str] = {}
    per_series = defaultdict(lambda: {"samples": 0, "bytes": 0, "min": None, "max": None})
    for r in rows:
        tab, xml = tls.local_paths(ddir, r)
        meta = tls.check_label(xml.read_bytes(), r)
        raw = tab.read_bytes()
        tls.check_header(raw)
        digest = hashlib.sha256(raw).hexdigest()
        if digest in first_by_hash:
            duplicates.append({"product": r["product"], "duplicate_of": first_by_hash[digest], "tab_sha256": digest})
            continue
        first_by_hash[digest] = r["product"]
        try:
            cols = tls.parse_body(raw)
        except tls.ContentError as e:
            content_rejects.append({"product": r["product"], "reason": str(e)})
            continue
        gas = r["gas"]
        for channel in tls.GAS_CHANNELS[gas]:
            sid = tls.series_id(gas, channel)
            values = cols[tls.CHANNELS[channel] - 1]
            ok, stats = tls.quality(values)
            if not ok:
                dropped.append({"product": r["product"], "series_id": sid, **stats})
                continue
            rel = Path("samples") / did / sid / f"{r['product']}.bin"
            payload = tls.to_le_int16(values)
            out = data_dir / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(payload)
            index_rows.append({
                "dataset_id": did,
                "series_id": sid,
                "sample_path": rel.as_posix(),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "source_lidvid": f"{tls.LID_PREFIX}{r['product']}::{r['version_id']}",
                "source_file": f"{r['file_stem']}.tab",
                "source_field": tls.FIELDS[tls.CHANNELS[channel]],
                "sam_experiment_id": r["eid"],
                "sam_experiment_mode": r["mode"],
                "sam_experiment_description": meta["sam_experiment_description"],
                "gas_window": gas,
                "laser_wavelength_um": tls.LASER_UM[gas],
                "scan_number": int(r["scan_number"]),
                "sol": int(meta["sol"]),
                "start_date_time": meta["start_date_time"],
                "min": stats["min"],
                "max": stats["max"],
                "distinct_values": stats["distinct"],
                "dominant_fraction": stats["dominant_fraction"],
            })
            s = per_series[sid]
            s["samples"] += 1
            s["bytes"] += len(payload)
            s["min"] = stats["min"] if s["min"] is None else min(s["min"], stats["min"])
            s["max"] = stats["max"] if s["max"] is None else max(s["max"], stats["max"])

    limit = int(len(rows) * tls.MAX_CONTENT_REJECT_FRACTION)
    if len(content_rejects) > limit:
        raise SystemExit(f"{len(content_rejects)} content rejects exceed {limit}")
    if len(duplicates) != tls.EXPECTED_DUPLICATE_PRODUCTS:
        raise SystemExit(f"{len(duplicates)} duplicate products, expected {tls.EXPECTED_DUPLICATE_PRODUCTS}")
    with open(idir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": did,
        "products_pinned": len(rows),
        "content_rejects": content_rejects,
        "duplicate_products": duplicates,
        "dropped_channel_samples": dropped,
        "samples": len(index_rows),
        "bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "series": {sid: per_series[sid] for sid, _, _ in tls.all_series()},
        "products_by_mode_gas": dict(Counter(f"{r['mode']}_{r['gas']}" for r in rows)),
    }
    (fdir / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for sid, _, _ in tls.all_series():
        s = per_series[sid]
        print(f"{sid}: samples={s['samples']} bytes={s['bytes']} range={s['min']}..{s['max']}")
    print(f"samples={summary['samples']} bytes={summary['bytes']} content_rejects={len(content_rejects)} duplicate_products={len(duplicates)} dropped_channel_samples={len(dropped)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
