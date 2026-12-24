#!/usr/bin/env python3
"""Build the FIVES fundus green-channel samples from the pinned test parquet.

Usage:
  fives_build.py check-download <parquet>   (download-time semantic validation)
  fives_build.py build <data_root>

Pure standard library, no network. Every row of the pinned test split parquet
(200 rows, 5 row groups) is read in stored order: the `image.bytes` PNG, the
`image_id` string and the `image.path` string (provenance only). The `mask`
column is never decoded. Each PNG is decoded strictly (fives_png); the fixed
top-left 112x64 burned-in camera-text box is blanked to the frame's own
aperture background (guarded, see fives_common.OVERLAY_*), and the redacted
green plane is written as one raw 2048x2048 uint8 sample.
"""

from __future__ import annotations

import collections
import hashlib
import json
import multiprocessing
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fives_common as C  # noqa: E402
import fives_png  # noqa: E402
import fives_pq as pq  # noqa: E402


class BuildError(RuntimeError):
    pass


def open_checked(path: Path, check_sha: bool = True):
    size = path.stat().st_size
    if size != C.PARQUET_BYTES:
        raise BuildError(f"{path.name} is {size} bytes, pinned {C.PARQUET_BYTES}")
    if check_sha:
        digest = C.sha256_file(path)
        if digest != C.PARQUET_SHA256:
            raise BuildError(f"{path.name} sha256 {digest} != pinned {C.PARQUET_SHA256}")
    fh = path.open("rb")
    meta = pq.read_metadata(fh, size)
    leaves = pq.schema_leaves(meta)
    got = {k: v["max_def"] for k, v in leaves.items()}
    if got != C.EXPECTED_LEAVES or any(v["type"] != 6 or v["max_rep"] for v in leaves.values()):
        raise BuildError(f"unexpected parquet schema {got}")
    if meta[3] != C.NUM_ROWS:
        raise BuildError(f"parquet has {meta[3]} rows, expected {C.NUM_ROWS}")
    groups = pq.row_groups(meta)
    if [g["num_rows"] for g in groups] != C.ROW_GROUP_ROWS:
        raise BuildError(f"row-group layout {[g['num_rows'] for g in groups]} != {C.ROW_GROUP_ROWS}")
    for gi, g in enumerate(groups):
        for path_name in ("image.bytes", "image.path", "image_id"):
            col = g["columns"][path_name]
            if col["codec"] not in (0, 1):
                raise BuildError(f"row group {gi} {path_name}: unsupported codec {col['codec']}")
            if col["num_values"] != g["num_rows"]:
                raise BuildError(f"row group {gi} {path_name}: {col['num_values']} values for {g['num_rows']} rows")
    return fh, meta, leaves, groups


def read_rows(fh, leaves, groups, gi: int, stats: dict):
    g = groups[gi]
    pngs = list(pq.iter_byte_array_column(fh, g["columns"]["image.bytes"], leaves["image.bytes"], stats))
    ids = list(pq.iter_byte_array_column(fh, g["columns"]["image_id"], leaves["image_id"]))
    paths = list(pq.iter_byte_array_column(fh, g["columns"]["image.path"], leaves["image.path"]))
    if not (len(pngs) == len(ids) == len(paths) == g["num_rows"]):
        raise BuildError(f"row group {gi}: column lengths differ")
    out = []
    for png, image_id, path in zip(pngs, ids, paths):
        if png is None:
            raise BuildError(f"row group {gi}: null image.bytes (nulls are fatal)")
        if image_id is None:
            raise BuildError(f"row group {gi}: null image_id")
        sid = image_id.decode("utf-8")
        if not C.IMAGE_ID_RE.match(sid):
            raise BuildError(f"row group {gi}: unexpected image_id {sid!r}")
        out.append((png, sid, None if path is None else path.decode("utf-8")))
    return out


def check_download(path: Path) -> None:
    fh, meta, leaves, groups = open_checked(path, check_sha=False)
    with fh:
        stats: dict = {}
        g = groups[0]
        first = next(pq.iter_byte_array_column(fh, g["columns"]["image.bytes"], leaves["image.bytes"], stats))
        ihdr, _idat, _info = fives_png.parse_chunks(first)
        fives_png.check_ihdr(ihdr)
    print(
        f"parquet_ok rows={meta[3]} row_groups={len(groups)} created_by={meta.get(6, b'').decode()} "
        f"first_png_bytes={len(first)} ihdr={tuple(ihdr)}"
    )


def redact_overlay(plane: bytes, width: int = C.WIDTH) -> tuple[bytes, int, int]:
    """Blank the burned-in camera-text box to the frame's aperture background.

    Returns (redacted_plane, fill_value, changed_pixels). Raises BuildError if
    the guard strips exceed OVERLAY_GUARD_MAX or the fill exceeds
    OVERLAY_FILL_MAX. Row-slice implementation (verify has its own).
    """

    def region(y0, y1, x0, x1):
        return b"".join(plane[y * width + x0 : y * width + x1] for y in range(y0, y1))

    for reg in C.OVERLAY_GUARD_REGIONS:
        peak = max(region(*reg))
        if peak > C.OVERLAY_GUARD_MAX:
            raise BuildError(f"overlay guard: value {peak} > {C.OVERLAY_GUARD_MAX} in region {reg}")
    counts = collections.Counter(region(*C.OVERLAY_FILL_REGION))
    top = max(counts.values())
    fill = min(v for v, c in counts.items() if c == top)
    if fill > C.OVERLAY_FILL_MAX:
        raise BuildError(f"overlay fill value {fill} > {C.OVERLAY_FILL_MAX}")
    y0, y1, x0, x1 = C.OVERLAY_BOX
    out = bytearray(plane)
    blank = bytes([fill]) * (x1 - x0)
    changed = 0
    for y in range(y0, y1):
        a = y * width + x0
        seg = out[a : a + (x1 - x0)]
        changed += (x1 - x0) - seg.count(fill)
        out[a : a + (x1 - x0)] = blank
    return bytes(out), fill, changed


def _decode_job(job):
    row, image_id, png, out_path = job
    try:
        plane, info = fives_png.decode_green(png)
        plane, fill, changed = redact_overlay(plane)
    except (fives_png.DecodeError, BuildError) as exc:
        return {"row": row, "error": f"{image_id}: {exc}"}
    stats = C.plane_stats(plane)
    reason = C.degenerate_reason(stats)
    if reason:
        return {"row": row, "error": f"{image_id}: degenerate green plane: {reason}"}
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(plane)
    os.replace(tmp, out_path)
    return {
        "row": row,
        "sha256": hashlib.sha256(plane).hexdigest(),
        "png_sha256": hashlib.sha256(png).hexdigest(),
        "png_bytes": len(png),
        "info": info,
        "stats": stats,
        "overlay_fill_value": fill,
        "overlay_redacted_pixels": changed,
    }


def build(data_root: Path) -> None:
    did = C.DATASET_ID
    parquet = data_root / "downloads" / did / C.PARQUET_NAME
    sample_dir = data_root / "samples" / did / C.SERIES_ID
    index_dir = data_root / "index" / did
    filtered_dir = data_root / "filtered" / did
    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    sample_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    fh, meta, leaves, groups = open_checked(parquet)
    page_stats: dict = {}
    rows: dict[int, dict] = {}
    dropped: list[dict] = []
    seen_ids: set[str] = set()
    seen_sha: dict[str, str] = {}
    filter_totals = [0, 0, 0, 0, 0]
    ancillary: collections.Counter = collections.Counter()
    workers = max(1, min(32, (os.cpu_count() or 2) - 1))
    row = 0
    with fh, multiprocessing.get_context("fork").Pool(workers) as pool:
        for gi in range(len(groups)):
            records = read_rows(fh, leaves, groups, gi, page_stats)
            jobs = []
            for png, image_id, path in records:
                if image_id in seen_ids:
                    raise BuildError(f"duplicate image_id {image_id}")
                seen_ids.add(image_id)
                if image_id in C.KNOWN_DUPLICATE_DROPS:
                    dropped.append({"row": row, "image_id": image_id, "png_sha256": hashlib.sha256(png).hexdigest(),
                                    "duplicate_of": C.KNOWN_DUPLICATE_DROPS[image_id]})
                    row += 1
                    continue
                out = sample_dir / C.sample_name(row, image_id)
                jobs.append((row, image_id, png, str(out)))
                rows[row] = {"row": row, "image_id": image_id, "source_image_path": path, "row_group": gi, "out": out}
                row += 1
            for res in pool.map(_decode_job, jobs, chunksize=1):
                if "error" in res:
                    raise BuildError(res["error"])
                rec = rows[res["row"]]
                if res["sha256"] in seen_sha:
                    raise BuildError(f"duplicate green plane: {rec['image_id']} == {seen_sha[res['sha256']]}")
                seen_sha[res["sha256"]] = rec["image_id"]
                rec.update(res)
                for k, v in enumerate(res["info"]["filter_rows"]):
                    filter_totals[k] += v
                ancillary.update(res["info"]["ancillary"])
            print(f"row_group={gi} rows={len(jobs)} done_total={row}", flush=True)
    if row != C.NUM_ROWS:
        raise BuildError(f"read {row} rows, expected {C.NUM_ROWS}")
    if len(rows) != C.NUM_SAMPLES or len(dropped) != len(C.KNOWN_DUPLICATE_DROPS):
        raise BuildError(f"decoded {len(rows)} rows / dropped {len(dropped)}, expected {C.NUM_SAMPLES} / {len(C.KNOWN_DUPLICATE_DROPS)}")
    by_id = {rec["image_id"]: rec for rec in rows.values()}
    for d in dropped:
        twin = by_id.get(d["duplicate_of"])
        if twin is None or not (d["png_sha256"] == twin["png_sha256"] == C.KNOWN_DUPLICATE_PNG_SHA256):
            raise BuildError(f"pinned duplicate {d['image_id']} is not byte-identical to {d['duplicate_of']}")

    index_rows = []
    classes: collections.Counter = collections.Counter()
    for rec in (rows[k] for k in sorted(rows)):
        cls = C.IMAGE_ID_RE.match(rec["image_id"]).group(2)
        classes[cls] += 1
        index_rows.append(
            {
                "dataset_id": did,
                "series_id": C.SERIES_ID,
                "role": "primary",
                "sample_path": rec["out"].relative_to(data_root).as_posix(),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": C.SAMPLE_BYTES,
                "value_count": C.SAMPLE_BYTES,
                "sample_format": "raw homogeneous uint8 fundus green-channel image",
                "sample_rank": 2,
                "sample_shape": [C.HEIGHT, C.WIDTH],
                "sample_axes": ["image_row_y", "image_column_x"],
                "natural_record_kind": "fives_fundus_photograph_png_image",
                "source_resource": "fives_test_parquet",
                "source_row": rec["row"],
                "source_row_group": rec["row_group"],
                "image_id": rec["image_id"],
                "diagnosis_group": C.CLASS_NAMES[cls],
                "source_image_path": rec["source_image_path"],
                "source_png_bytes": rec["png_bytes"],
                "source_png_sha256": rec["png_sha256"],
                "png_idat_chunks": rec["info"]["idat_chunks"],
                "png_filter_rows": rec["info"]["filter_rows"],
                "sha256": rec["sha256"],
                "overlay_box": list(C.OVERLAY_BOX),
                "overlay_fill_value": rec["overlay_fill_value"],
                "overlay_redacted_pixels": rec["overlay_redacted_pixels"],
                **rec["stats"],
            }
        )
    changed = sorted(r["overlay_redacted_pixels"] for r in index_rows)
    fills = collections.Counter(r["overlay_fill_value"] for r in index_rows)
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as out:
        for r in index_rows:
            out.write(json.dumps(r, sort_keys=True) + "\n")
    aggregate = hashlib.sha256(
        "".join(f"{Path(r['sample_path']).name}\t{r['sha256']}\n" for r in index_rows).encode()
    ).hexdigest()
    summary = {
        "dataset_id": did,
        "series_id": C.SERIES_ID,
        "samples": len(index_rows),
        "total_values": C.SAMPLE_BYTES * len(index_rows),
        "total_bytes": C.SAMPLE_BYTES * len(index_rows),
        "parquet_sha256": C.PARQUET_SHA256,
        "parquet_created_by": meta.get(6, b"").decode(),
        "image_bytes_pages": page_stats.get("pages", 0),
        "image_bytes_pages_crc_checked": page_stats.get("crc_checked", 0),
        "diagnosis_groups": {C.CLASS_NAMES[k]: v for k, v in sorted(classes.items())},
        "png_filter_rows": dict(zip(["none", "sub", "up", "average", "paeth"], filter_totals)),
        "png_ancillary_chunks": dict(sorted(ancillary.items())),
        "zero_fraction_min": min(r["zero_fraction"] for r in index_rows),
        "zero_fraction_max": max(r["zero_fraction"] for r in index_rows),
        "zero_fraction_mean": round(sum(r["zero_fraction"] for r in index_rows) / len(index_rows), 6),
        "min_distinct_values": min(r["distinct_values"] for r in index_rows),
        "max_modal_fraction": max(r["modal_fraction"] for r in index_rows),
        "global_min_value": min(r["min_value"] for r in index_rows),
        "global_max_value": max(r["max_value"] for r in index_rows),
        "aggregate_sha256": aggregate,
        "overlay_box": list(C.OVERLAY_BOX),
        "overlay_redacted_pixels_total": sum(changed),
        "overlay_redacted_pixels_min": changed[0],
        "overlay_redacted_pixels_median": changed[len(changed) // 2],
        "overlay_redacted_pixels_max": changed[-1],
        "overlay_frames_unchanged": sum(1 for c in changed if c == 0),
        "overlay_fill_values": {str(k): v for k, v in sorted(fills.items())},
        "source_rows": C.NUM_ROWS,
        "dropped_duplicate_rows": dropped,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "check-download":
        check_download(Path(argv[2]))
        return 0
    if len(argv) == 3 and argv[1] == "build":
        build(Path(argv[2]))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except (BuildError, pq.ParquetError, fives_png.DecodeError) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
