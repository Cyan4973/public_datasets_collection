#!/usr/bin/env python3
"""Validate downloads and build samples for swisstopo_smr25_national_map_palette_index_u8.

  validate --sources S --download-dir D     (called by download.sh)
  build    --sources S --data-root R        (called by build.sh)

One sample per sheet: the full-resolution IFD0 of the komb GeoTIFF, decoded
to height*width uint8 palette indices, row-major, tile padding cropped, colour
map NOT applied.
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import os
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smr_tiff  # noqa: E402

DATASET_ID = "swisstopo_smr25_national_map_palette_index_u8"
SERIES_ID = "palette_index_u8"
WIDTH, HEIGHT, TILE = 14000, 9600, 512


def load_sources(path: Path) -> list[dict]:
    with path.open(newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != 6:
        raise SystemExit(f"sources.tsv must list 6 sheets, found {len(rows)}")
    return rows


def colormap_sha256(cmap: list[int]) -> str:
    return hashlib.sha256(struct.pack(f"<{len(cmap)}H", *cmap)).hexdigest()


def header_check(path: Path, row: dict) -> dict:
    size = path.stat().st_size
    with path.open("rb") as fh:
        def read_at(off, n):
            fh.seek(off)
            return fh.read(n)
        prof = smr_tiff.read_ifd0(read_at, size)
    smr_tiff.check_profile(prof)
    if (prof["width"], prof["height"]) != (int(row["width"]), int(row["height"])) or \
            (prof["width"], prof["height"]) != (WIDTH, HEIGHT):
        raise SystemExit(f"{path.name}: raster {prof['width']}x{prof['height']} != pinned {WIDTH}x{HEIGHT}")
    if (prof["tile_width"], prof["tile_height"]) != (TILE, TILE):
        raise SystemExit(f"{path.name}: tile size {prof['tile_width']}x{prof['tile_height']} != 512x512")
    if colormap_sha256(prof["colormap"]) != row["colormap_sha256"]:
        raise SystemExit(f"{path.name}: colour map differs from the pinned komb colour table")
    if prof["next_ifd"] == 0:
        raise SystemExit(f"{path.name}: no overview IFDs; not the expected COG layout")
    for off, cnt in zip(prof["tile_offsets"], prof["tile_byte_counts"]):
        if off + cnt > size:
            raise SystemExit(f"{path.name}: tile data beyond end of file")
    return prof


def cmd_validate(args) -> None:
    rows = load_sources(args.sources)
    cmaps = {r["colormap_sha256"] for r in rows}
    if len(cmaps) != 1:
        raise SystemExit("pinned sheets do not share one colour table")
    for row in rows:
        path = args.download_dir / row["asset_name"]
        prof = header_check(path, row)
        # Decode one interior tile fully as a semantic smoke test.
        across = -(-WIDTH // TILE)
        k = 9 * across + 13
        with path.open("rb") as fh:
            fh.seek(prof["tile_offsets"][k])
            tile = smr_tiff.lzw_decode(fh.read(prof["tile_byte_counts"][k]), TILE * TILE)
        distinct = len(set(tile))
        if distinct < 2:
            raise SystemExit(f"{path.name}: centre tile is constant")
        print(f"valid {row['asset_name']} {prof['width']}x{prof['height']} tiles={len(prof['tile_offsets'])} "
              f"centre_tile_distinct={distinct}")
    print(f"validated {len(rows)} sheets; shared colour table {cmaps.pop()[:16]}")


def cmd_build(args) -> None:
    root = args.data_root
    rows = load_sources(args.sources)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    flt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows, stats = [], []
    for row in rows:
        path = dl / row["asset_name"]
        with path.open("rb") as fh:
            h = hashlib.sha256()
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != row["sha256"]:
            raise SystemExit(f"{path.name}: sha256 mismatch against sources.tsv")
        header_check(path, row)
        t0 = time.time()
        prof, raster = smr_tiff.decode_sheet(str(path))
        if len(raster) != WIDTH * HEIGHT:
            raise SystemExit(f"{path.name}: decoded {len(raster)} values")
        hist = [raster.count(bytes((v,))) for v in range(256)]
        if sum(hist) != len(raster):
            raise SystemExit("histogram does not cover the raster")
        used = [v for v in range(256) if hist[v]]
        mode = max(range(256), key=lambda v: hist[v])
        share = hist[mode] / len(raster)
        if len(used) < 8 or share >= 0.95:
            raise SystemExit(f"{path.name}: degenerate raster (distinct={len(used)} mode_share={share:.3f})")
        name = f"{row['item_id']}.bin"
        tmp = out_dir / (name + ".tmp")
        with tmp.open("wb") as fh:
            fh.write(raster)
        os.replace(tmp, out_dir / name)
        sha = hashlib.sha256(raster).hexdigest()
        warn = " FILL_WARNING(>=0.80)" if share >= 0.80 else ""
        print(f"sheet {row['sheet']} edition {row['edition_year']}: {WIDTH}x{HEIGHT} distinct={len(used)} "
              f"mode={mode} mode_share={share:.4f} min={used[0]} max={used[-1]} "
              f"decode_s={time.time() - t0:.1f}{warn}", flush=True)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(raster),
            "value_count": len(raster),
            "sample_shape": [HEIGHT, WIDTH],
            "sample_axes": ["y", "x"],
            "sheet": row["sheet"],
            "edition_year": int(row["edition_year"]),
            "source_asset": row["asset_name"],
            "min": used[0],
            "max": used[-1],
            "distinct_values": len(used),
            "mode_value": mode,
            "mode_share": round(share, 6),
            "sha256": sha,
        })
        stats.append({"sheet": row["sheet"], "item_id": row["item_id"], "histogram": hist,
                      "mode_value": mode, "mode_share": share, "sha256": sha})
        del raster
    if len({r["sha256"] for r in index_rows}) != len(index_rows):
        raise SystemExit("duplicate sheet rasters")
    with (idx_dir / "samples.jsonl").open("w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with (flt_dir / "build_stats.json").open("w") as fh:
        json.dump({"dataset_id": DATASET_ID, "sheets": stats}, fh, indent=1)
    total = sum(r["sample_size_bytes"] for r in index_rows)
    print(f"built {len(index_rows)} samples, {total} bytes")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--sources", type=Path, required=True)
    v.add_argument("--download-dir", type=Path, required=True)
    b = sub.add_parser("build")
    b.add_argument("--sources", type=Path, required=True)
    b.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()
    {"validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
