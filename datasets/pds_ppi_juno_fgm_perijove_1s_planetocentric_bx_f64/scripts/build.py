#!/usr/bin/env python3
"""Build Juno FGM perijove 1-s planetocentric BX float64 samples from local files only."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fgm  # noqa: E402

DATASET_ID = "pds_ppi_juno_fgm_perijove_1s_planetocentric_bx_f64"
SERIES_ID = "bx_planetocentric_1s_f64"


def main() -> int:
    recipe_dir = Path(sys.argv[1])
    data_root = Path(sys.argv[2])
    prod_dir = data_root / "downloads" / DATASET_ID / "products"
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.f64"):
        old.unlink()

    lines = (recipe_dir / "sources.tsv").read_text(encoding="ascii").splitlines()
    header = lines[0].split("\t")
    sources = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line]
    if len(sources) != 82:
        raise SystemExit(f"FATAL sources.tsv lists {len(sources)} products, expected 82")

    rows_out = []
    stats = {"products": [], "total_values": 0, "float32_exact_values": 0, "abs_ge_1e4": 0, "abs_ge_1e5": 0}
    for src in sources:
        name = src["stem"].rsplit("/", 1)[-1]
        lbl = prod_dir / f"{name}.lbl"
        sts = prod_dir / f"{name}.sts"
        if hashlib.md5(lbl.read_bytes()).hexdigest() != src["label_md5"]:
            raise SystemExit(f"FATAL label MD5 mismatch {name}")
        if hashlib.md5(sts.read_bytes()).hexdigest() != src["sts_md5"]:
            raise SystemExit(f"FATAL .sts MD5 mismatch {name}")
        label = fgm.parse_label(str(lbl), src["stem"], src["perijove"])
        if label["md5"] != src["sts_md5"] or label["rows"] != int(src["rows"]) or label["offset"] != int(src["table_offset"]):
            raise SystemExit(f"FATAL label disagrees with sources.tsv {name}")
        out = fgm.decode_table(str(sts), label)
        values = out["values"]
        if len(values) != label["rows"]:
            raise SystemExit(f"FATAL decoded {len(values)} rows != ROWS {label['rows']} {name}")
        payload = struct.pack(f"<{len(values)}d", *values)
        path = sample_dir / f"{name}.f64"
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, path)
        stored = struct.unpack(f"<{len(values)}d", payload)
        f32_exact = sum(1 for v in stored if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        ge4 = sum(1 for v in stored if abs(v) >= 1e4)
        ge5 = sum(1 for v in stored if abs(v) >= 1e5)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "perijove": int(src["perijove"]),
            "product_id": name[:-4].upper(),
            "source_file": name + ".sts",
            "first_time": out["first_time"],
            "last_time": out["last_time"],
            "gaps_over_1p5s": out["gaps_over_1p5s"],
            "max_step_s": out["max_step_s"],
            "range_codes": out["range_codes"],
            "min": min(stored),
            "max": max(stored),
            "distinct_values": len(set(stored)),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        rows_out.append(row)
        stats["products"].append({"product": name, "rows": len(values), "float32_exact": f32_exact, "abs_ge_1e4": ge4, "abs_ge_1e5": ge5})
        stats["total_values"] += len(values)
        stats["float32_exact_values"] += f32_exact
        stats["abs_ge_1e4"] += ge4
        stats["abs_ge_1e5"] += ge5
        print(f"sample pj={src['perijove']} values={len(values)} min={row['min']} max={row['max']} gaps={row['gaps_over_1p5s']}")

    index_path = index_dir / "samples.jsonl"
    with open(index_path.with_suffix(".tmp"), "w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path.with_suffix(".tmp"), index_path)
    stats["sample_count"] = len(rows_out)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in rows_out)
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(f"built samples={len(rows_out)} values={stats['total_values']} bytes={stats['total_size_bytes']} "
          f"float32_exact={stats['float32_exact_values']} abs_ge_1e4={stats['abs_ge_1e4']} abs_ge_1e5={stats['abs_ge_1e5']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
