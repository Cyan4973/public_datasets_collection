#!/usr/bin/env python3
"""Build S-BIAD2418 fast-FLIM lifetime samples from local downloads only.

Each selected raw TIFF contributes its whole plane 1 (fast-FLIM lifetime,
uint16) as one sample. The downloaded plane bytes are the TIFF strip payload
of IFD1, which ImageJ wrote little-endian, contiguous and uncompressed; the
sample is that W*H uint16 raster in row-major order, unchanged.
"""
from __future__ import annotations

import collections
import csv
import hashlib
import json
import shutil
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tiff_layout import validate_layout  # noqa: E402

DATASET_ID = "bia_sbiad2418_falcon_flim_lifetime_u16"
SERIES_ID = "falcon_flim_fast_lifetime_u16"
MAX_ZERO_SHARE = 0.5
MIN_SAMPLES = 8
MAX_PRIMARY_BYTES = 1_000_000_000


def read_selection(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader((l for l in handle if not l.startswith("#")), delimiter="\t"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(8 << 20):
            digest.update(block)
    return digest.hexdigest()


def plane_stats(values: array) -> dict:
    n = len(values)
    hist = collections.Counter(values)
    zeros = hist.get(0, 0)
    clipped = hist.get(65535, 0)
    nonzero = sorted((v, c) for v, c in hist.items() if v)
    nz_total = n - zeros

    def quantile(q: float) -> int:
        target = q * (nz_total - 1)
        seen = 0
        for v, c in nonzero:
            seen += c
            if seen > target:
                return v
        return nonzero[-1][0] if nonzero else 0

    return {
        "value_count": n,
        "min": min(hist),
        "max": max(hist),
        "distinct_values": len(hist),
        "zero_count": zeros,
        "zero_share": zeros / n,
        "clip_65535_count": clipped,
        "clip_65535_share": clipped / n,
        "nonzero_p01": quantile(0.01) if nz_total else 0,
        "nonzero_median": quantile(0.5) if nz_total else 0,
        "nonzero_p99": quantile(0.99) if nz_total else 0,
    }


def main() -> int:
    recipe_dir = Path(sys.argv[1])
    data_root = Path(sys.argv[2])
    download_dir = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    series_dir = samples_root / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filter_dir = data_root / "filtered" / DATASET_ID

    rows = read_selection(recipe_dir / "scripts" / "selection.tsv")
    if not rows:
        raise SystemExit("empty selection")
    shutil.rmtree(samples_root, ignore_errors=True)
    series_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filter_dir.mkdir(parents=True, exist_ok=True)

    index_rows, dropped, per_sample = [], [], []
    for row in rows:
        stem = row["file_name"][: -len(".tif")]
        width, height = int(row["width"]), int(row["height"])
        plane_bytes = int(row["plane_bytes"])
        header = (download_dir / "tiff" / f"{stem}.header").read_bytes()
        tail = (download_dir / "tiff" / f"{stem}.tail").read_bytes()
        layout = validate_layout(header, tail, int(row["ifd0_offset"]), int(row["file_size"]))
        if (layout["width"], layout["height"], layout["plane_bytes"], layout["plane1_offset"]) != (
            width, height, plane_bytes, int(row["plane1_offset"])):
            raise SystemExit(f"layout disagrees with selection for {stem}: {layout}")
        plane_path = download_dir / "planes" / f"{stem}.lifetime_plane1.u16le"
        if not plane_path.is_file() or plane_path.stat().st_size != plane_bytes:
            raise SystemExit(f"missing or wrong-sized plane: {plane_path}; run download.sh")
        digest = sha256_file(plane_path)
        recorded = (plane_path.parent / (plane_path.name + ".sha256")).read_text().split()[0]
        if digest != recorded or (row["plane_sha256"] != "-" and digest != row["plane_sha256"]):
            raise SystemExit(f"plane SHA-256 mismatch for {stem}: {digest}")
        values = array("H")
        values.frombytes(plane_path.read_bytes())
        if sys.byteorder != "little":
            values.byteswap()
        stats = plane_stats(values)
        record = {"file_name": row["file_name"], "leap_id": row["leap_id"], "outcome": row["outcome"],
                  "width": width, "height": height, "plane_sha256": digest, **stats}
        per_sample.append(record)
        print(f"{stem} {width}x{height} zero={stats['zero_share']:.4f} clip65535={stats['clip_65535_share']:.5f} "
              f"nz_p01/med/p99={stats['nonzero_p01']}/{stats['nonzero_median']}/{stats['nonzero_p99']} "
              f"max={stats['max']} distinct={stats['distinct_values']}")
        if stats["min"] == stats["max"]:
            dropped.append({"file_name": row["file_name"], "reason": "constant"})
            continue
        if stats["zero_share"] > MAX_ZERO_SHARE:
            dropped.append({"file_name": row["file_name"], "reason": f"zero_share {stats['zero_share']:.4f} > {MAX_ZERO_SHARE}"})
            print(f"  dropped: zero share above {MAX_ZERO_SHARE}")
            continue
        out = series_dir / f"{stem}.u16"
        shutil.copyfile(plane_path, out)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": plane_bytes,
            "value_count": width * height,
            "shape": [height, width],
            "axes": ["image_row", "image_column"],
            "source_file": "FLIM/raw/" + row["file_name"],
            "source_plane": "IFD1 (ImageJ channel 2 of 2)",
            "leap_id": row["leap_id"],
            "outcome": row["outcome"],
            "plane_sha256": digest,
            "min": stats["min"],
            "max": stats["max"],
            "zero_share": round(stats["zero_share"], 6),
            "clip_65535_share": round(stats["clip_65535_share"], 6),
            "nonzero_median": stats["nonzero_median"],
            "nonzero_p99": stats["nonzero_p99"],
            "distinct_values": stats["distinct_values"],
        })

    total = sum(r["sample_size_bytes"] for r in index_rows)
    if len(index_rows) < MIN_SAMPLES:
        raise SystemExit(f"only {len(index_rows)} samples survived (< {MIN_SAMPLES})")
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total} exceed cap")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for r in index_rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    (filter_dir / "ingest_stats.json").write_text(json.dumps({
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "selected": len(rows),
        "emitted": len(index_rows), "dropped": dropped, "total_size_bytes": total,
        "per_sample": per_sample}, indent=1, sort_keys=True) + "\n")
    print(f"build_summary samples={len(index_rows)} dropped={len(dropped)} total_bytes={total} "
          f"values={total // 2}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
