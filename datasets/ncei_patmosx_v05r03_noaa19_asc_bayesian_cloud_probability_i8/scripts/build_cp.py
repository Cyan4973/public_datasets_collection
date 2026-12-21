#!/usr/bin/env python3
"""Build: decode cloud_probability from the local byte ranges, one raw int8 grid per granule."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import patmosx_cp as m  # noqa: E402

SERIES_ID = "cloud_probability_i8"


def main() -> int:
    data_root = Path(sys.argv[1])
    sources = m.load_sources(Path(sys.argv[2]))
    dl = data_root / "downloads" / m.DATASET_ID
    sample_dir = data_root / "samples" / m.DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / m.DATASET_ID
    filt_dir = data_root / "filtered" / m.DATASET_ID
    for d in (sample_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()
    rows = []
    hist_total = {}
    seen = {}
    for name, row in sorted(sources.items(), key=lambda kv: kv[1]["date"]):
        grid, prof, info = m.decode_granule(dl / f"{name}.ranges", row, index="name")
        if prof["sha256"] in seen:
            raise SystemExit(f"FATAL: {name} duplicates {seen[prof['sha256']]}")
        seen[prof["sha256"]] = name
        out = sample_dir / f"cloud_probability_{row['date']}.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(grid)
        tmp.rename(out)
        for code in range(256):
            n = grid.count(bytes((code,)))
            if n:
                hist_total[code] = hist_total.get(code, 0) + n
        rec = {
            "dataset_id": m.DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(grid),
            "value_count": len(grid),
            "shape": [m.NY, m.NX],
            "axes": ["latitude_row", "longitude_column"],
            "date": row["date"],
            "source_file": name,
            "source_url": f"https://www.ncei.noaa.gov/data/avhrr-reflectance-cloud-properties-patmos-extended/access/2015/{name}",
            "source_size_bytes": row["size"],
            "source_etag": row["etag"],
            "fetched_bytes": info["fetched_bytes"],
            "chunk_stored_bytes": info["chunk_stored_bytes"],
            "filter_masks": info["filter_masks"],
            "min": prof["min"],
            "max": prof["max"],
            "valid_min": prof["valid_min"],
            "valid_max": prof["valid_max"],
            "fill_value": m.FILL,
            "fill_count": prof["fill_count"],
            "fill_fraction": round(prof["fill_fraction"], 6),
            "distinct_values": prof["distinct"],
            "top_code": prof["top_code"],
            "top_share": round(prof["top_share"], 6),
            "sha256": prof["sha256"],
        }
        rows.append(rec)
        print(f"{row['date']} fill={prof['fill_fraction']:.4f} top={prof['top_code']}:{prof['top_share']:.4f} "
              f"distinct={prof['distinct']} fetched={info['fetched_bytes']}", flush=True)
    total_values = sum(r["value_count"] for r in rows)
    top_code, top_n = max(hist_total.items(), key=lambda kv: kv[1])
    global_top = top_n / total_values
    if global_top >= m.MAX_TOP_SHARE:
        raise SystemExit(f"FATAL: code {top_code} covers {global_top:.3f} of all values")
    tmp = index_dir / "samples.jsonl.tmp"
    with open(tmp, "w") as fh:
        for rec in rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    tmp.rename(index_dir / "samples.jsonl")
    summary = {
        "dataset_id": m.DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": total_values,
        "total_values": total_values,
        "global_fill_fraction": hist_total.get(m.FILL & 0xFF, 0) / total_values,
        "global_top_code": top_code - 256 if top_code >= 128 else top_code,
        "global_top_share": global_top,
        "global_share_126": hist_total.get(126, 0) / total_values,
        "fetched_bytes": sum(r["fetched_bytes"] for r in rows),
        "histogram": {str(k - 256 if k >= 128 else k): v for k, v in sorted(hist_total.items())},
    }
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "histogram"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
