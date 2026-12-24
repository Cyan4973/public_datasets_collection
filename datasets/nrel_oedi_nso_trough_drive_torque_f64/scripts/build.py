#!/usr/bin/env python3
"""Build one little-endian float64 R1_DO_Torque sample per pinned UTC day (local files only).

usage: build.py <data_root> <recipe_dir>
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nso_common as C  # noqa: E402
import nso_pq as P  # noqa: E402


def main(data_root: str, recipe_dir: str) -> None:
    root = Path(data_root)
    days = C.load_days(recipe_dir)
    out_dir = root / "samples" / C.DATASET_ID / C.SERIES_ID
    idx_dir = root / "index" / C.DATASET_ID
    filt_dir = root / "filtered" / C.DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    wanted = set()
    rows = []
    stats = []
    for r in days:
        p = C.paths(root, r["date"])
        tail = p["tail"].read_bytes()
        meta = P.parse_footer(tail, r["size"])
        info = P.column_info(meta, C.COLUMN)
        C.check_info(info, r)
        values, st = P.decode_double_chunk(p["chunk"].read_bytes(), info)
        kept, n_null, n_nan = P.kept_values(values)
        if n_null != r["null_count"]:
            raise SystemExit(f"FATAL: {r['date']}: {n_null} nulls decoded, footer says {r['null_count']}")
        raw = kept.tobytes()
        if not raw:
            raise SystemExit(f"FATAL: {r['date']}: no values kept")
        distinct = len({raw[i : i + 8] for i in range(0, len(raw), 8)})
        if distinct < C.MIN_DISTINCT:
            raise SystemExit(f"FATAL: {r['date']}: only {distinct} distinct values")
        dest = root / p["sample_rel"]
        tmp = dest.with_suffix(".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, dest)
        wanted.add(dest.name)
        # min/max computed from the stored float64 values
        vmin = min(kept)
        vmax = max(kept)
        rows.append(
            {
                "dataset_id": C.DATASET_ID,
                "series_id": C.SERIES_ID,
                "sample_path": p["sample_rel"],
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": len(kept),
                "utc_day": r["date"],
                "source_key": r["key"],
                "source_etag": r["etag"],
                "source_rows": len(values),
                "dropped_null": n_null,
                "dropped_nan": n_nan,
                "min": vmin,
                "max": vmax,
                "distinct_bit_patterns": distinct,
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        )
        stats.append({"date": r["date"], "rows": len(values), "nulls": n_null, "nans": n_nan, "kept": len(kept),
                      "pages": {str(k): v for k, v in st["pages"].items()}, "dictionary_size": st["dictionary_size"]})
        print(f"{r['date']}: rows={len(values)} null={n_null} nan={n_nan} kept={len(kept)} distinct={distinct} "
              f"min={vmin} max={vmax}", flush=True)
    for f in out_dir.iterdir():
        if f.name not in wanted:
            print(f"removing stale sample {f.name}")
            f.unlink()
    tmp = idx_dir / "samples.jsonl.tmp"
    tmp.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in rows), encoding="utf-8")
    os.replace(tmp, idx_dir / "samples.jsonl")
    total = sum(x["sample_size_bytes"] for x in rows)
    (filt_dir / "ingest_stats.json").write_text(
        json.dumps({"samples": len(rows), "total_size_bytes": total,
                    "value_count": sum(x["value_count"] for x in rows), "days": stats}, indent=1) + "\n",
        encoding="utf-8",
    )
    print(f"built {len(rows)} samples, {total} bytes")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
