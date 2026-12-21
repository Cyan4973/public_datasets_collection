#!/usr/bin/env python3
"""Build step (local files only): decode each pinned ST_CDIST COG into one raw
little-endian int16 raster sample, compute per-sample statistics, enforce the
shared bounds, and write the sample index and ingest statistics.

Usage: build_cdist.py <data_root> <recipe_dir>
"""
from __future__ import annotations

import array
import base64
import csv
import hashlib
import json
import math
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdist_bounds as B  # noqa: E402
import cdist_cog as cog  # noqa: E402
import plan_check  # noqa: E402
import rights_check  # noqa: E402

CHUNK_ROWS = 256


def to_signed(u: int) -> int:
    return u - 0x10000 if u & 0x8000 else u


def pair_counter(a: bytes, b: bytes) -> Counter:
    """Counter of 32-bit codes (low 16 = a[i], high 16 = b[i]) over two equal-length int16 LE buffers."""
    buf = bytearray(2 * len(a))
    buf[0::4] = a[0::2]
    buf[1::4] = a[1::2]
    buf[2::4] = b[0::2]
    buf[3::4] = b[1::2]
    codes = array.array("I")
    codes.frombytes(bytes(buf))
    if sys.byteorder != "little":
        codes.byteswap()
    return Counter(codes)


def stats(raster: bytes, width: int, height: int) -> dict:
    values = Counter()
    hpairs = Counter()
    vpairs = Counter()
    row_bytes = 2 * width
    for r0 in range(0, height, CHUNK_ROWS):
        r1 = min(height, r0 + CHUNK_ROWS)
        block = raster[r0 * row_bytes:r1 * row_bytes]
        arr = array.array("h")
        arr.frombytes(block)
        if sys.byteorder != "little":
            arr.byteswap()
        values.update(arr)
        hpairs.update(pair_counter(block[:-2], block[2:]))
        # remove the pairs that straddle a row boundary inside this block
        for r in range(r0 + 1, r1):
            off = r * row_bytes - r0 * row_bytes
            code = int.from_bytes(block[off - 2:off], "little") | (int.from_bytes(block[off:off + 2], "little") << 16)
            hpairs[code] -= 1
        v1 = min(r1, height - 1)
        if v1 > r0:
            top = raster[r0 * row_bytes:v1 * row_bytes]
            bottom = raster[(r0 + 1) * row_bytes:(v1 + 1) * row_bytes]
            vpairs.update(pair_counter(top, bottom))
    total = width * height
    fill = values.get(B.FILL, 0)
    valid = total - fill
    valid_hist = {k: c for k, c in values.items() if k != B.FILL}
    negative = sum(c for k, c in valid_hist.items() if k < 0)
    mean = sum(k * c for k, c in valid_hist.items()) / valid if valid else 0.0
    var = sum(c * (k - mean) ** 2 for k, c in valid_hist.items()) / valid if valid else 0.0
    entropy = -sum((c / total) * math.log2(c / total) for c in values.values() if c)
    top_value, top_count = values.most_common(1)[0]

    def lipschitz(pairs: Counter) -> tuple[int, int, int]:
        n = bad = dmax = 0
        for code, c in pairs.items():
            if not c:
                continue
            a, b = to_signed(code & 0xFFFF), to_signed(code >> 16)
            if a == B.FILL or b == B.FILL:
                continue
            d = abs(a - b)
            n += c
            if d > B.LIPSCHITZ_STEP:
                bad += c
            dmax = max(dmax, d)
        return n, bad, dmax

    hn, hbad, hmax = lipschitz(hpairs)
    vn, vbad, vmax = lipschitz(vpairs)
    gt255 = sum(c for k, c in valid_hist.items() if k > 255)
    return {
        "value_count": total,
        "fill_count": fill,
        "fill_fraction": fill / total,
        "valid_count": valid,
        "negative_valid_count": negative,
        "zero_count": values.get(0, 0),
        "zero_fraction_of_valid": values.get(0, 0) / valid if valid else 0.0,
        "gt255_count": gt255,
        "gt255_fraction": gt255 / total,
        "valid_min": min(valid_hist) if valid_hist else None,
        "valid_max": max(valid_hist) if valid_hist else None,
        "distinct_valid": len(valid_hist),
        "valid_mean": mean,
        "valid_std": math.sqrt(var),
        "entropy_bits": entropy,
        "top_value": top_value,
        "top_value_fraction": top_count / total,
        "h_valid_pairs": hn,
        "h_pairs_gt_step": hbad,
        "h_max_abs_diff": hmax,
        "v_valid_pairs": vn,
        "v_pairs_gt_step": vbad,
        "v_max_abs_diff": vmax,
    }


def check(name: str, s: dict, overview_fill: float) -> None:
    lo, hi = B.FILL_FRACTION_RANGE
    if s["valid_count"] < B.MIN_VALID:
        raise SystemExit(f"{name}: only {s['valid_count']} valid pixels")
    if not lo <= s["fill_fraction"] <= hi:
        raise SystemExit(f"{name}: fill fraction {s['fill_fraction']:.4f} outside {B.FILL_FRACTION_RANGE}")
    if s["negative_valid_count"]:
        raise SystemExit(f"{name}: {s['negative_valid_count']} negative non-fill values")
    zlo, zhi = B.ZERO_OF_VALID_RANGE
    if not zlo <= s["zero_fraction_of_valid"] <= zhi:
        raise SystemExit(f"{name}: zero (cloud) fraction of valid {s['zero_fraction_of_valid']:.4f} outside {B.ZERO_OF_VALID_RANGE}")
    if s["distinct_valid"] < B.MIN_DISTINCT_VALID or s["valid_max"] < B.MIN_VALID_MAX:
        raise SystemExit(f"{name}: degenerate ({s['distinct_valid']} distinct, max {s['valid_max']})")
    if s["top_value_fraction"] >= B.MAX_SINGLE_VALUE_FRACTION:
        raise SystemExit(f"{name}: value {s['top_value']} covers {s['top_value_fraction']:.3f} of the sample")
    for axis in ("h", "v"):
        if s[f"{axis}_pairs_gt_step"] > B.MAX_LIPSCHITZ_VIOLATION * s["valid_count"]:
            raise SystemExit(f"{name}: {s[f'{axis}_pairs_gt_step']} {axis}-neighbour pairs differ by > "
                             f"{B.LIPSCHITZ_STEP} (distance field broken / bad decode?)")
    if abs(s["fill_fraction"] - overview_fill) > B.MAX_OVERVIEW_FILL_DELTA:
        raise SystemExit(f"{name}: fill {s['fill_fraction']:.4f} vs pinned overview fill {overview_fill}")


def main(argv: list[str]) -> int:
    data_root, recipe_dir = Path(argv[1]), Path(argv[2])
    download_dir = data_root / "downloads" / B.DATASET_ID
    scene_dir = download_dir / "scenes"
    plan_path = download_dir / "download_plan.tsv"
    receipts_path = download_dir / "download_receipts.tsv"
    rights_path = download_dir / "rights_receipts.tsv"
    filter_dir = data_root / "filtered" / B.DATASET_ID
    index_dir = data_root / "index" / B.DATASET_ID
    out_dir = data_root / "samples" / B.DATASET_ID / B.SERIES_ID

    for required in (plan_path, receipts_path, rights_path):
        if not required.is_file():
            raise SystemExit(f"missing {required}; run download.sh first")
    with rights_path.open(encoding="utf-8", newline="") as fh:
        rights_rows = list(csv.DictReader(fh, delimiter="\t"))
    for receipt in rights_rows:
        saved = download_dir / "rights" / receipt["file"]
        if receipt.get("check") != "ok" or not saved.is_file() or saved.stat().st_size != int(receipt["size_bytes"]) \
                or hashlib.sha256(saved.read_bytes()).hexdigest() != receipt["sha256"]:
            raise SystemExit(f"rights evidence {receipt['file']} missing, not ok, or changed since download")
        if rights_check.main(["rights_check", receipt["kind"], str(saved)]) != 0:
            raise SystemExit(f"rights evidence {receipt['file']} no longer passes its check")
    kinds = {r["kind"] for r in rights_rows}
    if "mpc" not in kinds or not kinds & {"usgs", "aws"}:
        raise SystemExit(f"rights receipts need mpc plus usgs or aws; have {sorted(kinds)}")

    pinned = recipe_dir / "sources.tsv"
    if plan_path.read_bytes() != pinned.read_bytes():
        raise SystemExit(f"{plan_path} differs from the pinned {pinned}; rerun download.sh")
    plan = plan_check.load(str(plan_path))
    plan_check.check(plan, B.EXPECTED_SCENES, B.EXPECTED_DOWNLOAD_BYTES)
    with receipts_path.open(encoding="utf-8", newline="") as fh:
        receipts = {r["product_id"]: r for r in csv.DictReader(fh, delimiter="\t")}

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    filter_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)

    rows_out = []
    digests = set()
    for row in plan:
        source = scene_dir / row["url"].rsplit("/", 1)[1]
        data = source.read_bytes()
        if len(data) != int(row["size_bytes"]):
            raise SystemExit(f"{source.name}: size {len(data)} != plan {row['size_bytes']}")
        if base64.b64encode(hashlib.md5(data).digest()).decode() != row["content_md5_b64"]:
            raise SystemExit(f"{source.name}: Content-MD5 mismatch")
        sha = hashlib.sha256(data).hexdigest()
        if receipts.get(row["product_id"], {}).get("sha256") != sha:
            raise SystemExit(f"{source.name}: sha256 differs from download receipt")
        try:
            info = cog.structure(data)
            raster = cog.decode(data, info)
        except cog.CogError as exc:
            raise SystemExit(f"{source.name}: {exc}")
        del data
        width, height = info["width"], info["height"]
        if (height, width) != (int(row["proj_rows"]), int(row["proj_cols"])):
            raise SystemExit(f"{source.name}: IFD0 {height}x{width} != pinned {row['proj_rows']}x{row['proj_cols']}")
        s = stats(raster, width, height)
        check(source.name, s, float(row["ovr_fill"]))
        digest = hashlib.sha256(raster).hexdigest()
        if digest in digests:
            raise SystemExit(f"{source.name}: duplicate raster content")
        digests.add(digest)
        out = out_dir / f"{row['item_id']}__{row['region_id']}.bin"
        out.write_bytes(raster)
        entry = {
            "dataset_id": B.DATASET_ID,
            "series_id": B.SERIES_ID,
            "role": "primary",
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raster),
            "value_count": s["value_count"],
            "sample_format": "raw homogeneous int16 little-endian raster, row-major (source TIFF order)",
            "sample_rank": 2,
            "sample_shape": [height, width],
            "sample_axes": ["row_north_to_south", "column_west_to_east"],
            "natural_record_kind": B.NATURAL_RECORD_KIND,
            "source_format": B.SOURCE_FORMAT,
            "source_field": B.SOURCE_FIELD,
            "unit": "0.01 km (stored integer; km = value * 0.01)",
            "scale": 0.01,
            "fill_value": B.FILL,
            "stac_item_id": row["item_id"],
            "landsat_product_id": row["product_id"],
            "platform": row["platform"],
            "region_id": row["region_id"],
            "region_label": row["region_label"],
            "wrs_path": row["wrs_path"],
            "wrs_row": row["wrs_row"],
            "datetime": row["datetime"],
            "eo_cloud_cover": float(row["cloud_cover"]),
            "landsat_cloud_cover_land": None if row["cloud_cover_land"] == "NA" else float(row["cloud_cover_land"]),
            "view_sun_elevation": float(row["sun_elevation"]),
            "pixel_size_m": 30,
            "source_url": row["url"],
            "source_file": source.relative_to(data_root).as_posix(),
            "source_size_bytes": int(row["size_bytes"]),
            "source_content_md5_b64": row["content_md5_b64"],
            "source_sha256": sha,
            "tiff_compression": info["compression"],
            "tiff_predictor": info["predictor"],
            "tiff_tile": [info["tile_height"], info["tile_width"]],
            "gdal_nodata": info["gdal_nodata"],
            "min_value_stored": B.FILL if s["fill_count"] else s["valid_min"],
            "max_value_stored": s["valid_max"],
            "sha256": digest,
        }
        for key, value in s.items():
            if key == "value_count":
                continue
            entry[key] = round(value, 6) if isinstance(value, float) else value
        rows_out.append(entry)
        print(f"decoded {source.name} region={row['region_id']} shape={height}x{width} cloud={row['cloud_cover']} "
              f"fill={s['fill_fraction']:.4f} zero/valid={s['zero_fraction_of_valid']:.4f} "
              f"gt255={s['gt255_fraction']:.4f} max={s['valid_max']} distinct={s['distinct_valid']} "
              f"top={s['top_value']}@{s['top_value_fraction']:.3f} H={s['entropy_bits']:.2f}b "
              f"lip_h={s['h_pairs_gt_step']}/{s['h_valid_pairs']} (max {s['h_max_abs_diff']}) "
              f"lip_v={s['v_pairs_gt_step']}/{s['v_valid_pairs']} (max {s['v_max_abs_diff']})")
        del raster

    total_bytes = sum(r["sample_size_bytes"] for r in rows_out)
    total_values = sum(r["value_count"] for r in rows_out)
    if total_bytes > 1_000_000_000:
        raise SystemExit(f"primary bytes {total_bytes} exceed 1e9")
    gt255 = sum(r["gt255_count"] for r in rows_out)
    if gt255 / total_values < B.MIN_DATASET_GT255_FRACTION:
        raise SystemExit(f"dataset fraction of values > 255 is {gt255 / total_values:.4f} < {B.MIN_DATASET_GT255_FRACTION}")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    fill = sum(r["fill_count"] for r in rows_out)
    zero = sum(r["zero_count"] for r in rows_out)
    doc = {
        "dataset_id": B.DATASET_ID,
        "series_id": B.SERIES_ID,
        "samples": len(rows_out),
        "primary_values": total_values,
        "primary_sample_bytes": total_bytes,
        "fill_fraction_total": round(fill / total_values, 6),
        "zero_fraction_total": round(zero / total_values, 6),
        "gt255_fraction_total": round(gt255 / total_values, 6),
        "valid_max": max(r["valid_max"] for r in rows_out),
        "per_sample": [{k: r[k] for k in ("stac_item_id", "region_id", "eo_cloud_cover", "sample_shape", "fill_fraction",
                                          "zero_fraction_of_valid", "gt255_fraction", "valid_max", "distinct_valid",
                                          "top_value_fraction", "entropy_bits", "h_max_abs_diff", "v_max_abs_diff",
                                          "h_pairs_gt_step", "v_pairs_gt_step")} for r in rows_out],
        "rights_receipts": rights_rows,
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built dataset={B.DATASET_ID} samples={len(rows_out)} values={total_values} bytes={total_bytes} "
          f"fill={doc['fill_fraction_total']} zero={doc['zero_fraction_total']} gt255={doc['gt255_fraction_total']} "
          f"max={doc['valid_max']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
