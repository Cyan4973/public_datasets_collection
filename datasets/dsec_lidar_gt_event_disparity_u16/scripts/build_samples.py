#!/usr/bin/env python3
"""Build raw little-endian uint16 disparity rasters from the validated DSEC
disparity_event PNG members (local files only)."""
from __future__ import annotations

import csv
import json
import os
import shutil
import sys
import zlib
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dsec_zip  # noqa: E402

DATASET_ID = "dsec_lidar_gt_event_disparity_u16"
SERIES_ID = "dsec_event_disparity_u16"
NATURAL_RECORD_KIND = "dsec_lidar_gt_left_event_frame_disparity_map"
MAX_PRIMARY_BYTES = 1_000_000_000


def load_members(path: Path):
    rows = []
    with path.open(encoding="utf-8") as fh:
        for r in csv.reader(fh, delimiter="\t"):
            if not r or r[0].startswith("#"):
                continue
            rows.append({"seq": r[0], "member": r[1], "usize": int(r[8]), "crc32": r[9],
                         "png_members_in_zip": int(r[12]), "member_rank": int(r[13])})
    return rows


def work(args):
    png_path, out_path, usize, crc = args
    data = Path(png_path).read_bytes()
    if len(data) != usize or (zlib.crc32(data) & 0xFFFFFFFF) != int(crc, 16):
        raise SystemExit(f"downloaded PNG changed since validation: {png_path}")
    dsec_zip.check_png_header(data)
    w, h, vals = dsec_zip.decode_png_gray16(data)
    if (w, h) != (640, 480) or len(vals) != 640 * 480:
        raise SystemExit(f"unexpected shape {w}x{h}: {png_path}")
    raw = vals.tobytes() if sys.byteorder == "little" else _swap(vals)
    Path(out_path).write_bytes(raw)
    nz = [v for v in vals if v]
    return {
        "min": min(vals), "max": max(vals), "valid": len(nz),
        "valid_ge_256": sum(1 for v in nz if v >= 256),
        "min_valid": min(nz) if nz else 0, "size": len(raw), "count": len(vals),
    }


def _swap(vals):
    from array import array
    a = array("H", vals)
    a.byteswap()
    return a.tobytes()


def main():
    recipe_dir = Path(sys.argv[1])
    data_root = Path(os.environ["DATA_ROOT"])
    download_dir = data_root / "downloads" / DATASET_ID
    filter_dir = data_root / "filtered" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    series_dir = samples_root / SERIES_ID

    members = load_members(recipe_dir / "members.tsv")
    if len(members) != 656:
        raise SystemExit(f"members.tsv has {len(members)} rows, expected 656")
    shutil.rmtree(samples_root, ignore_errors=True)
    series_dir.mkdir(parents=True)
    filter_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)

    jobs = []
    for m in members:
        png = download_dir / m["seq"] / m["member"]
        if not png.is_file():
            raise SystemExit(f"missing downloaded member {png}; run download.sh first")
        out = series_dir / f"{m['seq']}__{Path(m['member']).stem}.bin"
        jobs.append((str(png), str(out), m["usize"], m["crc32"]))

    with Pool(min(16, os.cpu_count() or 1)) as pool:
        results = pool.map(work, jobs, chunksize=4)

    rows = []
    total = 0
    tot_vals = tot_valid = tot_ge = 0
    per_seq = {}
    for m, job, r in zip(members, jobs, results):
        if r["min"] == r["max"]:
            raise SystemExit(f"constant disparity map: {job[0]}")
        total += r["size"]
        tot_vals += r["count"]
        tot_valid += r["valid"]
        tot_ge += r["valid_ge_256"]
        per_seq[m["seq"]] = per_seq.get(m["seq"], 0) + 1
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": Path(job[1]).relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": r["size"],
            "value_count": r["count"],
            "min": r["min"],
            "max": r["max"],
            "valid_pixel_count": r["valid"],
            "valid_fraction": round(r["valid"] / r["count"], 6),
            "min_valid_code": r["min_valid"],
            "sample_geometry": "2d_raster",
            "sample_rank": 2,
            "sample_shape": [480, 640],
            "sample_axes": ["y", "x"],
            "natural_record_kind": NATURAL_RECORD_KIND,
            "source_sequence": m["seq"],
            "source_member": f"{m['seq']}_disparity_event.zip:{m['member']}",
            "source_member_crc32": m["crc32"],
            "member_rank_in_zip": m["member_rank"],
            "png_members_in_zip": m["png_members_in_zip"],
        })
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total} exceed cap")

    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(rows),
        "sequences": len(per_seq),
        "samples_per_sequence": per_seq,
        "primary_bytes": total,
        "primary_values": tot_vals,
        "valid_pixels": tot_valid,
        "valid_fraction": round(tot_valid / tot_vals, 6),
        "zero_fill_fraction": round(1 - tot_valid / tot_vals, 6),
        "valid_codes_ge_256_fraction": round(tot_ge / tot_valid, 6) if tot_valid else 0.0,
        "global_min_valid_code": min(r["min_valid_code"] for r in rows if r["valid_pixel_count"]),
        "global_max_code": max(r["max"] for r in rows),
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "samples_per_sequence"}, sort_keys=True))


if __name__ == "__main__":
    main()
