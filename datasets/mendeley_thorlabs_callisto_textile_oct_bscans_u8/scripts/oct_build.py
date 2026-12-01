#!/usr/bin/env python3
"""Build one raw uint8 sample per OCT B-scan PNG from the local zip only.

Usage: oct_build.py <data_root>
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oct_common as pins  # noqa: E402
from oct_png import PngError, decode_oct_png  # noqa: E402


def stats(pixels: bytes) -> dict:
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
    zip_path = data_root / "downloads" / pins.DATASET_ID / pins.ZIP_NAME
    sample_dir = data_root / "samples" / pins.DATASET_ID / pins.SERIES_ID
    index_dir = data_root / "index" / pins.DATASET_ID
    filtered_dir = data_root / "filtered" / pins.DATASET_ID
    members = pins.load_members()

    if not zip_path.is_file() or zip_path.stat().st_size != pins.ZIP_SIZE:
        raise SystemExit(f"FATAL: {zip_path} missing or not {pins.ZIP_SIZE} bytes; run download.sh")
    digest = hashlib.sha256()
    with zip_path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != pins.ZIP_SHA256:
        raise SystemExit(f"FATAL: {zip_path} sha256 {digest.hexdigest()} != pinned {pins.ZIP_SHA256}")

    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    sample_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    index_rows = []
    seen: dict[str, str] = {}
    ancillary_totals: dict[str, int] = {}
    filter_totals = [0, 0, 0, 0, 0]
    ignored: list[str] = []
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        if len(infos) != pins.ZIP_ENTRIES:
            raise SystemExit(f"FATAL: zip has {len(infos)} entries, expected {pins.ZIP_ENTRIES}")
        by_name = {}
        for info in infos:
            if pins.is_ignored_entry(info.filename):
                ignored.append(info.filename)
                continue
            by_name[info.filename] = info
        if sorted(by_name) != [m["member"] for m in members]:
            missing = sorted({m["member"] for m in members} - set(by_name))
            extra = sorted(set(by_name) - {m["member"] for m in members})
            raise SystemExit(f"FATAL: zip PNG members differ from pins: missing={missing[:5]} extra={extra[:5]}")
        for m in members:
            info = by_name[m["member"]]
            if info.file_size != m["size"] or info.CRC != m["crc32"]:
                raise SystemExit(f"FATAL: {m['member']} size/CRC differ from pins")
            data = archive.read(info)  # zipfile verifies the CRC-32
            try:
                pixels, png_info = decode_oct_png(data)
            except PngError as exc:
                raise SystemExit(f"FATAL: {m['member']}: {exc}")
            if len(pixels) != pins.VALUES_PER_SAMPLE:
                raise SystemExit(f"FATAL: {m['member']}: {len(pixels)} values")
            st = stats(pixels)
            if st["distinct_values"] < pins.MIN_DISTINCT_VALUES or st["modal_fraction"] > pins.MAX_MODAL_FRACTION:
                raise SystemExit(f"FATAL: {m['member']} degenerate: {st}")
            sha = hashlib.sha256(pixels).hexdigest()
            if sha in seen:
                raise SystemExit(f"FATAL: {m['member']} has the same pixels as {seen[sha]}")
            seen[sha] = m["member"]
            out_path = sample_dir / m["fabric"] / f"{m['stem']}.u8"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(pixels)
            for name, count in png_info["ancillary"].items():
                ancillary_totals[name] = ancillary_totals.get(name, 0) + count
            for i, count in enumerate(png_info["filter_rows"]):
                filter_totals[i] += count
            index_rows.append({
                "dataset_id": pins.DATASET_ID,
                "series_id": pins.SERIES_ID,
                "role": "primary",
                "sample_path": out_path.relative_to(data_root).as_posix(),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": pins.VALUES_PER_SAMPLE,
                "value_count": pins.VALUES_PER_SAMPLE,
                "sample_format": pins.SAMPLE_FORMAT,
                "sample_geometry": pins.SAMPLE_GEOMETRY,
                "sample_rank": 2,
                "sample_shape": [pins.HEIGHT, pins.WIDTH],
                "sample_axes": pins.SAMPLE_AXES,
                "natural_record_kind": pins.NATURAL_RECORD_KIND,
                "fabric_class": m["fabric_class"],
                "fabric": m["fabric"],
                "scan_time_hhmmss": m["scan_time"],
                "scan_date": "2020-07-17",
                "source_member": m["member"],
                "source_member_crc32": f"{m['crc32']:08x}",
                "sample_sha256": sha,
                **st,
            })
            if len(index_rows) % 100 == 0:
                print(f"decoded {len(index_rows)}/{len(members)} last={m['fabric']}/{m['stem']} "
                      f"modal={st['modal_value']}@{st['modal_fraction']}", flush=True)

    if len(index_rows) != pins.EXPECTED_SAMPLES:
        raise SystemExit(f"FATAL: emitted {len(index_rows)} samples")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for entry in index_rows:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
    aggregate = hashlib.sha256(
        "".join(f"{r['fabric']}/{Path(r['sample_path']).name}\t{r['sample_sha256']}\n" for r in index_rows).encode()
    ).hexdigest()
    modal_values: dict[str, int] = {}
    for r in index_rows:
        modal_values[str(r["modal_value"])] = modal_values.get(str(r["modal_value"]), 0) + 1
    zero = sorted(r["zero_fraction"] for r in index_rows)
    summary = {
        "dataset_id": pins.DATASET_ID,
        "samples": len(index_rows),
        "values": len(index_rows) * pins.VALUES_PER_SAMPLE,
        "per_fabric": {f: sum(1 for r in index_rows if r["fabric"] == f) for f in pins.FOLDER_COUNTS},
        "ignored_zip_entries": len(ignored),
        "ancillary_chunks": ancillary_totals,
        "filter_rows": dict(zip(["none", "sub", "up", "average", "paeth"], filter_totals)),
        "modal_value_counts": modal_values,
        "zero_fraction_min_median_max": [zero[0], zero[len(zero) // 2], zero[-1]],
        "max_modal_fraction": max(r["modal_fraction"] for r in index_rows),
        "mean_value_min_max": [min(r["mean_value"] for r in index_rows), max(r["mean_value"] for r in index_rows)],
        "distinct_values_min": min(r["distinct_values"] for r in index_rows),
        "aggregate_sha256": aggregate,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
