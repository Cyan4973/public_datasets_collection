#!/usr/bin/env python3
"""Build one raw uint8 sample per pinned EL PNG from local downloads only.

Usage: pvel_build.py <data_root>
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pvel_pins as pins  # noqa: E402
from pvel_png import PngError, decode_el_png  # noqa: E402


def read_file_info(path: Path) -> dict:
    """FILE_INFO.CSV: semicolon separated, header File_Name;Image_Type;...;bit."""
    text = path.read_bytes().decode("utf-8-sig")
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines[0].startswith("File_Name;Image_Type;File_Type;"):
        raise SystemExit(f"FATAL: FILE_INFO.CSV header unexpected: {lines[0]!r}")
    info = {}
    for line in lines[1:]:
        fields = line.split(";")
        if len(fields) < 8:
            raise SystemExit(f"FATAL: FILE_INFO.CSV row malformed: {line!r}")
        if fields[1] == "EL":
            info[fields[0]] = {"width": int(fields[4]), "height": int(fields[5]), "dpi": int(fields[6]), "bit": int(fields[7])}
    return info


def stats(pixels: bytes) -> dict:
    # bytes.count per value runs in C; 256 passes over ~7.6 MB is fast enough.
    histogram = [pixels.count(bytes((value,))) for value in range(256)]
    present = [v for v in range(256) if histogram[v]]
    n = len(pixels)
    modal_value = max(range(256), key=lambda v: (histogram[v], -v))
    return {
        "min_value": present[0],
        "max_value": present[-1],
        "distinct_values": len(present),
        "modal_value": modal_value,
        "modal_fraction": round(histogram[modal_value] / n, 6),
        "zero_fraction": round(histogram[0] / n, 6),
        "mean_value": round(sum(v * histogram[v] for v in present) / n, 6),
    }


def main() -> None:
    data_root = Path(sys.argv[1]).resolve()
    download_dir = data_root / "downloads" / pins.DATASET_ID
    sample_dir = data_root / "samples" / pins.DATASET_ID / pins.SERIES_ID
    index_dir = data_root / "index" / pins.DATASET_ID
    filtered_dir = data_root / "filtered" / pins.DATASET_ID
    rows = pins.load_pins()
    file_info = read_file_info(download_dir / "FILE_INFO.CSV")
    if set(file_info) != {r["filename"] for r in rows}:
        raise SystemExit("FATAL: FILE_INFO.CSV EL rows differ from the pinned EL file list")

    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    sample_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    index_rows = []
    seen_payloads: dict[str, str] = {}
    excluded: list[dict] = []
    dark_skipped: list[dict] = []
    color_types = {0: 0, 6: 0}
    ancillary_totals: dict[str, int] = {}
    filter_totals = [0, 0, 0, 0, 0]
    total_values = 0
    for row in rows:
        src = download_dir / "images" / "EL" / row["filename"]
        data = src.read_bytes()
        if len(data) != row["size_bytes"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise SystemExit(f"FATAL: {src} does not match the pinned size/sha256; re-run download.sh")
        meta = file_info[row["filename"]]
        if (meta["width"], meta["height"], meta["bit"]) != (row["width"], row["height"], 8):
            raise SystemExit(f"FATAL: FILE_INFO.CSV disagrees with pin for {row['filename']}: {meta}")
        try:
            pixels, info = decode_el_png(data, row["width"], row["height"], row["color_type"])
        except PngError as exc:
            raise SystemExit(f"FATAL: {row['filename']}: {exc}")
        n = row["width"] * row["height"]
        if len(pixels) != n:
            raise SystemExit(f"FATAL: {row['filename']}: decoded {len(pixels)} values, expected {n}")
        bright = n - sum(pixels.count(bytes((v,))) for v in range(pins.DARK_BRIGHT_THRESHOLD + 1))
        is_dark = bright < pins.DARK_MAX_BRIGHT_FRACTION * n
        if is_dark != row["dark_frame"]:
            raise SystemExit(f"FATAL: {row['filename']} dark-frame rule ({bright}/{n} pixels > "
                             f"{pins.DARK_BRIGHT_THRESHOLD} DN) disagrees with the pinned dark-frame list")
        if is_dark:
            dark_skipped.append({"filename": row["filename"], "bright_fraction": round(bright / n, 6)})
            print(f"skip {row['stem']}: no-EL dark frame ({bright}/{n} pixels > {pins.DARK_BRIGHT_THRESHOLD} DN)", flush=True)
            continue
        st = stats(pixels)
        if st["distinct_values"] < pins.MIN_DISTINCT_VALUES or st["modal_fraction"] > pins.MAX_MODAL_FRACTION:
            raise SystemExit(f"FATAL: {row['filename']} degenerate: {st}")
        digest = hashlib.sha256(pixels).hexdigest()
        if row["duplicate_of"]:
            twin = row["duplicate_of"]
            if seen_payloads.get(digest) != twin:
                raise SystemExit(f"FATAL: pinned duplicate {row['filename']} is no longer pixel-identical to {twin}")
            excluded.append({"filename": row["filename"], "duplicate_of": twin, "sample_sha256": digest})
            print(f"skip {row['stem']}: pixel-identical to {twin} (pinned source duplicate)", flush=True)
            continue
        if digest in seen_payloads:
            raise SystemExit(f"FATAL: {row['filename']} has the same pixels as {seen_payloads[digest]}")
        seen_payloads[digest] = row["filename"]
        out_path = sample_dir / f"{row['stem']}.u8"
        out_path.write_bytes(pixels)
        total_values += n
        color_types[info["color_type"]] += 1
        for name, count in info["ancillary"].items():
            ancillary_totals[name] = ancillary_totals.get(name, 0) + count
        for i, count in enumerate(info["filter_rows"]):
            filter_totals[i] += count
        index_rows.append(
            {
                "dataset_id": pins.DATASET_ID,
                "series_id": pins.SERIES_ID,
                "role": "primary",
                "sample_path": out_path.relative_to(data_root).as_posix(),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": n,
                "value_count": n,
                "sample_format": pins.SAMPLE_FORMAT,
                "sample_geometry": pins.SAMPLE_GEOMETRY,
                "sample_rank": 2,
                "sample_shape": [row["height"], row["width"]],
                "sample_axes": pins.SAMPLE_AXES,
                "natural_record_kind": pins.NATURAL_RECORD_KIND,
                "cell_id": row["cell_id"],
                "damage_id": row["damage_id"],
                "damage_group": row["damage_group"],
                "source_file": f"images/EL/{row['filename']}",
                "source_file_id": row["file_id"],
                "source_sha256": row["sha256"],
                "source_color_type": info["color_type"],
                "sample_sha256": digest,
                **st,
            }
        )
        print(f"sample {row['stem']} {row['width']}x{row['height']} ct={info['color_type']} "
              f"min={st['min_value']} max={st['max_value']} modal={st['modal_value']}@{st['modal_fraction']}", flush=True)

    if {d["filename"] for d in dark_skipped} != pins.DARK_FRAMES:
        raise SystemExit(f"FATAL: dark frames {dark_skipped} != {sorted(pins.DARK_FRAMES)}")
    if len(excluded) != len(pins.EXCLUDED_DUPLICATES):
        raise SystemExit(f"FATAL: excluded {excluded}, expected {pins.EXCLUDED_DUPLICATES}")
    if color_types != pins.EXPECTED_COLOR_TYPES:
        raise SystemExit(f"FATAL: colour type counts {color_types} differ from {pins.EXPECTED_COLOR_TYPES}")
    if len(index_rows) != pins.EXPECTED_SAMPLES or total_values != pins.EXPECTED_VALUES:
        raise SystemExit(f"FATAL: emitted {len(index_rows)} samples / {total_values} values")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for entry in index_rows:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
    aggregate = hashlib.sha256(
        "".join(f"{Path(r['sample_path']).name}\t{r['sample_sha256']}\n" for r in index_rows).encode()
    ).hexdigest()
    summary = {
        "dataset_id": pins.DATASET_ID,
        "samples": len(index_rows),
        "values": total_values,
        "source_color_types": {str(k): v for k, v in color_types.items()},
        "ancillary_chunks": ancillary_totals,
        "filter_rows": dict(zip(["none", "sub", "up", "average", "paeth"], filter_totals)),
        "cells": {cell: sum(1 for r in index_rows if r["cell_id"] == cell) for cell in ("0.1", "0.2")},
        "damage_groups": {g: sum(1 for r in index_rows if r["damage_group"] == g) for g in ("damage", "soiling")},
        "max_modal_fraction": max(r["modal_fraction"] for r in index_rows),
        "aggregate_sha256": aggregate,
        "excluded_duplicates": excluded,
        "excluded_dark_frames": dark_skipped,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
