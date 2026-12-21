#!/usr/bin/env python3
"""Build: decode /1/EBSD/Data/Bands of every pinned .h5oina map (local files
only) into one raw uint8 sample per map, plus samples.jsonl and a per-map
report (filtered/<id>/map_report.jsonl)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bands_common as C  # noqa: E402
import h5oina as H  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    recipe_dir = Path(__file__).resolve().parent.parent
    maps = C.load_maps(recipe_dir)
    dl_dir = data_root / "downloads" / C.DATASET_ID
    out_dir = data_root / "samples" / C.DATASET_ID / C.SERIES_ID
    idx_dir = data_root / "index" / C.DATASET_ID
    flt_dir = data_root / "filtered" / C.DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()

    rows, reports = [], []
    for m in maps:
        src = dl_dir / m["remote_path"]
        if not src.is_file():
            raise SystemExit(f"FATAL: missing local file {src} (run download.sh)")
        if src.stat().st_size != m["size_bytes"]:
            raise SystemExit(f"FATAL: {src} has {src.stat().st_size} bytes, pinned {m['size_bytes']}")
        fh, mm = H.open_file(str(src))
        try:
            raw, rep = C.decode_map(mm, m)
        except (H.H5Error, C.MapError) as exc:
            raise SystemExit(f"FATAL: {m['map_id']}: {exc}")
        finally:
            mm.close()
            fh.close()
        rel = Path("samples") / C.DATASET_ID / C.SERIES_ID / f"{m['map_id']}.bin"
        tmp = data_root / (str(rel) + ".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, data_root / rel)
        rows.append({
            "dataset_id": C.DATASET_ID,
            "series_id": C.SERIES_ID,
            "sample_path": str(rel),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(raw),
            "value_count": len(raw),
            "shape": [rep["y_cells"], rep["x_cells"]],
            "axes": ["y_row", "x_column"],
            "map_id": m["map_id"],
            "specimen": m["specimen"],
            "trial": m["trial"],
            "source_file": m["remote_path"],
            "source_sha256": m["sha256"],
            "band_cap": rep["band_cap"],
            "camera_exposure_time": rep["camera_exposure_time"],
            "min": rep["min"],
            "max": rep["max"],
            "zero_fraction": round(rep["zero_fraction"], 6),
            "mode_value": rep["mode_value"],
            "mode_fraction": round(rep["mode_fraction"], 6),
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
        reports.append(rep)
        hist = " ".join(f"{k}:{v}" for k, v in rep["histogram"].items())
        print(f"{m['map_id']:28s} {rep['x_cells']}x{rep['y_cells']} cap={rep['band_cap']} "
              f"exp={rep['camera_exposure_time']:.3f} hit={rep['header_hit_rate']:.2f}% "
              f"max={rep['max']} mode={rep['mode_value']}@{rep['mode_fraction']:.3f} hist[{hist}]")

    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(flt_dir / "map_report.jsonl", "w") as fh:
        for r in reports:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    caps = sorted({r["band_cap"] for r in reports})
    fill = [r["map_id"] for r in reports if r["mode_fraction"] >= 0.8]
    print(f"samples={len(rows)} total_bytes={total} band_caps={caps}")
    print(f"maps with one value >= 80% ({len(fill)}): {', '.join(fill) or '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
