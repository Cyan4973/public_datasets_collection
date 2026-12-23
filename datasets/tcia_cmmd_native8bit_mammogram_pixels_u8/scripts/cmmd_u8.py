#!/usr/bin/env python3
"""Select, validate and build native 8-bit CMMD mammogram Pixel Data samples.

Subcommands:
  select      reproduce the deterministic series selection from getSeries JSON
  check-pins  assert the live catalog still yields exactly the pinned selection
  check-zip   validate one downloaded getImageWithMD5Hash series archive and
              write its member inventory (used by download.sh)
  build       emit one raw uint8 sample per DICOM instance plus the index
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dicom_walk as dw  # noqa: E402

DATASET_ID = "tcia_cmmd_native8bit_mammogram_pixels_u8"
SERIES_ID = "cmmd_mammogram_pixel_u8"
COLLECTION = "CMMD"
COLLECTION_DOI = "https://doi.org/10.7937/tcia.eqde-4b16"
LICENSE_URI = "https://creativecommons.org/licenses/by/4.0/"
SELECTION_STEP = 50
MG_FOR_PRESENTATION_SOP = "1.2.840.10008.5.1.4.1.1.1.2"
TRANSFER_SYNTAX = "1.2.840.10008.1.2.1"
ROWS = 2294
COLUMNS = 1914
PIXEL_BYTES = ROWS * COLUMNS  # 4,390,716 one-byte pixels
# Per-image FileSize bucket of the 1,774 single-byte series; the sole
# double-byte series (~8.79 MB/image, tcia_cmmd_mammography_u16) falls outside.
MIN_BYTES_PER_IMAGE = PIXEL_BYTES
MAX_BYTES_PER_IMAGE = PIXEL_BYTES + 100_000
NATURAL_RECORD_KIND = "complete_dicom_mammogram_pixel_plane"
SOURCE_FIELD = "Pixel Data (7FE0,0010)"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------
# selection


def select_rows(rows: list[dict]) -> list[dict]:
    keep = []
    for row in rows:
        if row.get("Collection") != COLLECTION or row.get("Modality") != "MG":
            continue
        count = int(row.get("ImageCount") or 0)
        size = int(row.get("FileSize") or 0)
        if count <= 0 or not (MIN_BYTES_PER_IMAGE <= size / count <= MAX_BYTES_PER_IMAGE):
            continue
        keep.append(row)
    keep.sort(key=lambda row: row["SeriesInstanceUID"])
    return keep[::SELECTION_STEP]


def check_license(row: dict) -> None:
    name = str(row.get("LicenseName", ""))
    uri = str(row.get("LicenseURI", "")).rstrip("/") + "/"
    if name != "Creative Commons Attribution 4.0 International License" or uri != LICENSE_URI:
        raise SystemExit(f"series {row.get('SeriesInstanceUID')} no longer declares CC BY 4.0")
    if str(row.get("CollectionURI", "")).lower() != COLLECTION_DOI:
        raise SystemExit("CMMD collection DOI changed")


def read_pins(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader((line for line in handle if not line.startswith("#")), delimiter="\t"))
    pins = []
    for expected_ordinal, row in enumerate(rows, 1):
        if int(row["ordinal"]) != expected_ordinal:
            raise SystemExit("pin file ordinals are not 1..N")
        pins.append({
            "ordinal": expected_ordinal,
            "series_instance_uid": row["series_instance_uid"],
            "image_count": int(row["image_count"]),
            "file_size_bytes": int(row["file_size_bytes"]),
        })
    return pins


def cmd_select(args) -> None:
    rows = json.loads(Path(args.metadata).read_text(encoding="utf-8"))
    selected = select_rows(rows)
    lines = [
        "# Deterministic CMMD selection: single-byte MG series (FileSize/ImageCount in the",
        f"# 2294x1914 uint8 bucket), sorted by SeriesInstanceUID, every {SELECTION_STEP}th from index 0.",
        "ordinal\tseries_instance_uid\timage_count\tfile_size_bytes",
    ]
    for ordinal, row in enumerate(selected, 1):
        lines.append(f"{ordinal}\t{row['SeriesInstanceUID']}\t{int(row['ImageCount'])}\t{int(row['FileSize'])}")
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    images = sum(int(row["ImageCount"]) for row in selected)
    print(f"selected_series={len(selected)} images={images} primary_bytes={images * PIXEL_BYTES}")


def cmd_check_pins(args) -> None:
    rows = json.loads(Path(args.metadata).read_text(encoding="utf-8"))
    if not isinstance(rows, list) or len(rows) < 1000:
        raise SystemExit("getSeries response is not the expected CMMD series list")
    if any(row.get("Collection") != COLLECTION for row in rows):
        raise SystemExit("getSeries response contains non-CMMD rows")
    for row in rows:
        check_license(row)
    selected = select_rows(rows)
    pins = read_pins(Path(args.pins))
    live = [
        (row["SeriesInstanceUID"], int(row["ImageCount"]), int(row["FileSize"])) for row in selected
    ]
    pinned = [(pin["series_instance_uid"], pin["image_count"], pin["file_size_bytes"]) for pin in pins]
    if live != pinned:
        raise SystemExit("live CMMD catalog no longer reproduces the pinned selection")
    images = sum(pin["image_count"] for pin in pins)
    print(
        f"catalog_series={len(rows)} pinned_series={len(pins)} pinned_images={images} "
        f"license=CC-BY-4.0 selection=ok"
    )


# --------------------------------------------------------------------------
# DICOM decode


def parse_instance(data: bytes, series_uid: str) -> tuple[bytes, dict]:
    """Return (pixel bytes, provenance) or raise on any schema deviation."""
    elements = dw.walk(data)
    table = dw.as_dict(data, elements)
    last_tag, last_vr, pixel_offset, pixel_length = elements[-1]
    if last_tag != (0x7FE0, 0x0010) or last_vr not in (b"OB", b"OW"):
        raise dw.DicomError("Pixel Data is not the final top-level element")
    if pixel_length != PIXEL_BYTES or pixel_offset + pixel_length != len(data):
        raise dw.DicomError(f"Pixel Data length {pixel_length} != {PIXEL_BYTES}")
    expected_text = {
        (0x0002, 0x0010): TRANSFER_SYNTAX,
        (0x0008, 0x0016): MG_FOR_PRESENTATION_SOP,
        (0x0008, 0x0060): "MG",
        (0x0008, 0x0068): "FOR PRESENTATION",
        (0x0020, 0x000E): series_uid,
        (0x0028, 0x0004): "MONOCHROME2",
        (0x0028, 0x2110): "00",
        (0x0028, 0x1052): "0",
        (0x0028, 0x1053): "1",
    }
    for tag, expected in expected_text.items():
        actual = dw.text(data, table, tag)
        if actual != expected:
            raise dw.DicomError(f"tag {tag[0]:04X},{tag[1]:04X} = {actual!r}, expected {expected!r}")
    expected_us = {
        (0x0028, 0x0002): 1,
        (0x0028, 0x0010): ROWS,
        (0x0028, 0x0011): COLUMNS,
        (0x0028, 0x0100): 8,
        (0x0028, 0x0101): 8,
        (0x0028, 0x0102): 7,
        (0x0028, 0x0103): 0,
    }
    for tag, expected in expected_us.items():
        actual = dw.u16(data, table, tag)
        if actual != expected:
            raise dw.DicomError(f"tag {tag[0]:04X},{tag[1]:04X} = {actual!r}, expected {expected!r}")
    laterality = dw.text(data, table, (0x0020, 0x0062))
    if laterality not in ("L", "R"):
        raise dw.DicomError(f"unexpected ImageLaterality {laterality!r}")
    return data[pixel_offset:pixel_offset + pixel_length], {
        "image_laterality": laterality,
        "pixel_data_offset": pixel_offset,
        "sop_instance_uid": dw.text(data, table, (0x0008, 0x0018)),
    }


def pixel_stats(payload: bytes) -> dict:
    count = len(payload)
    shifted_xor = int.from_bytes(payload[:-1], "little") ^ int.from_bytes(payload[1:], "little")
    transitions = (count - 1) - shifted_xor.to_bytes(count - 1, "little").count(0)
    present = set(payload)
    return {
        "distinct_values": len(present),
        "maximum": max(present),
        "minimum": min(present),
        "sha256": sha256(payload),
        "transition_count": transitions,
        "value_count": count,
        "zero_count": payload.count(0),
    }


def degenerate_reason(stats: dict) -> str | None:
    if stats["distinct_values"] < 64:
        return "fewer than 64 distinct grey levels"
    if stats["transition_count"] < 100_000:
        return "fewer than 100,000 adjacent-value transitions"
    if stats["value_count"] - stats["zero_count"] < 100_000:
        return "fewer than 100,000 non-zero pixels"
    return None


# --------------------------------------------------------------------------
# archives


def expected_members(image_count: int) -> set[str]:
    return {f"{k:08d}.dcm" for k in range(1, image_count + 1)} | {"md5hashes.csv"}


def read_archive(archive: Path, pin: dict) -> list[tuple[str, bytes, str]]:
    """Open a series archive and return [(member, bytes, server_md5)] in member order."""
    if not zipfile.is_zipfile(archive):
        raise ValueError(f"{archive.name} is not a ZIP archive")
    with zipfile.ZipFile(archive) as zf:
        infos = [info for info in zf.infolist() if not info.is_dir()]
        names = {info.filename for info in infos}
        if names != expected_members(pin["image_count"]) or len(infos) != len(names):
            raise ValueError(f"{archive.name}: member inventory {sorted(names)} unexpected")
        if any(info.flag_bits & 0x1 for info in infos):
            raise ValueError(f"{archive.name}: encrypted member")
        md5_rows = list(csv.DictReader(io.StringIO(zf.read("md5hashes.csv").decode("ascii"))))
        md5 = {row["Filename"]: row["MD5Hash"].strip().lower() for row in md5_rows}
        dcm_names = sorted(names - {"md5hashes.csv"})
        if set(md5) != set(dcm_names) or len(md5_rows) != len(dcm_names):
            raise ValueError(f"{archive.name}: md5hashes.csv does not list exactly the DICOM members")
        out = []
        for name in dcm_names:
            data = zf.read(name)
            if hashlib.md5(data).hexdigest() != md5[name]:
                raise ValueError(f"{archive.name}:{name} fails the server MD5")
            out.append((name, data, md5[name]))
    total = sum(len(data) for _, data, _ in out)
    if total != pin["file_size_bytes"]:
        raise ValueError(f"{archive.name}: DICOM bytes {total} != catalog FileSize {pin['file_size_bytes']}")
    return out


def archive_path(download_dir: Path, pin: dict) -> Path:
    return download_dir / "series" / f"{pin['ordinal']:02d}_{pin['series_instance_uid']}.zip"


def inventory_path(download_dir: Path, pin: dict) -> Path:
    return download_dir / "inventory" / f"{pin['ordinal']:02d}_{pin['series_instance_uid']}.json"


def cmd_check_zip(args) -> None:
    download_dir = Path(args.download_dir)
    pins = read_pins(Path(args.pins))
    pin = pins[args.ordinal - 1]
    archive = archive_path(download_dir, pin)
    members = read_archive(archive, pin)
    records = []
    for name, data, md5 in members:
        payload, provenance = parse_instance(data, pin["series_instance_uid"])
        stats = pixel_stats(payload)
        reason = degenerate_reason(stats)
        if reason:
            raise SystemExit(f"{archive.name}:{name} degenerate: {reason}")
        records.append({
            "dicom_bytes": len(data),
            "dicom_md5": md5,
            "dicom_sha256": sha256(data),
            "member": name,
            "pixel_sha256": stats["sha256"],
        })
    payload = {
        "image_count": pin["image_count"],
        "file_size_bytes": pin["file_size_bytes"],
        "ordinal": pin["ordinal"],
        "records": records,
        "series_instance_uid": pin["series_instance_uid"],
    }
    target = inventory_path(download_dir, pin)
    target.parent.mkdir(parents=True, exist_ok=True)
    previous = json.loads(target.read_text(encoding="utf-8")) if target.exists() else None
    if previous is not None and previous != payload:
        raise SystemExit(f"{archive.name}: DICOM members differ from the recorded inventory")
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(target)
    print(f"series_ok ordinal={pin['ordinal']} images={len(records)} dicom_bytes={pin['file_size_bytes']}")


# --------------------------------------------------------------------------
# build


def cmd_build(args) -> None:
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir)
    pins = read_pins(Path(args.pins))
    samples_dir.mkdir(parents=True, exist_ok=True)
    for stale in samples_dir.glob("*.bin"):
        stale.unlink()
    entries = []
    seen = set()
    laterality_counts = {"L": 0, "R": 0}
    for pin in pins:
        archive = archive_path(download_dir, pin)
        inventory = json.loads(inventory_path(download_dir, pin).read_text(encoding="utf-8"))
        members = read_archive(archive, pin)
        if [(r["member"], r["dicom_sha256"]) for r in inventory["records"]] != [
            (name, sha256(data)) for name, data, _ in members
        ]:
            raise SystemExit(f"{archive.name}: DICOM members differ from download inventory")
        for name, data, _ in members:
            payload, provenance = parse_instance(data, pin["series_instance_uid"])
            stats = pixel_stats(payload)
            reason = degenerate_reason(stats)
            if reason:
                raise SystemExit(f"{archive.name}:{name} degenerate: {reason}")
            if stats["sha256"] in seen:
                raise SystemExit(f"{archive.name}:{name} duplicates an earlier image")
            seen.add(stats["sha256"])
            laterality_counts[provenance["image_laterality"]] += 1
            output = samples_dir / f"s{pin['ordinal']:02d}_{Path(name).stem}.bin"
            output.write_bytes(payload)
            entries.append({
                "bit_width": 8,
                "dataset_id": DATASET_ID,
                "distinct_values": stats["distinct_values"],
                "element_size_bytes": 1,
                "endianness": "little",
                "image_laterality": provenance["image_laterality"],
                "maximum": stats["maximum"],
                "minimum": stats["minimum"],
                "natural_record_kind": NATURAL_RECORD_KIND,
                "numeric_kind": "uint",
                "role": "primary",
                "sample_axes": ["image_row", "image_column"],
                "sample_path": output.relative_to(data_root).as_posix(),
                "sample_shape": [ROWS, COLUMNS],
                "sample_size_bytes": len(payload),
                "series_id": SERIES_ID,
                "sha256": stats["sha256"],
                "source_field": SOURCE_FIELD,
                "source_member": name,
                "source_series_instance_uid": pin["series_instance_uid"],
                "source_sop_instance_uid": provenance["sop_instance_uid"],
                "transition_count": stats["transition_count"],
                "value_count": stats["value_count"],
                "zero_count": stats["zero_count"],
            })
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    tmp = index.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
    tmp.replace(index)
    total_values = sum(entry["value_count"] for entry in entries)
    total_zero = sum(entry["zero_count"] for entry in entries)
    stats_out = {
        "candidate_id": DATASET_ID,
        "images": len(entries),
        "laterality_counts": laterality_counts,
        "primary_bytes": total_values,
        "primary_values": total_values,
        "series": len(pins),
        "series_id": SERIES_ID,
        "zero_fraction": round(total_zero / total_values, 6),
        "zero_fraction_per_image_max": max(e["zero_count"] / e["value_count"] for e in entries),
        "zero_fraction_per_image_min": min(e["zero_count"] / e["value_count"] for e in entries),
    }
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats_out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"build_ok series={len(pins)} images={len(entries)} primary_bytes={total_values} "
        f"zero_fraction={stats_out['zero_fraction']}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("select")
    p.add_argument("--metadata", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-pins")
    p.add_argument("--metadata", required=True)
    p.add_argument("--pins", required=True)
    p = sub.add_parser("check-zip")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--pins", required=True)
    p.add_argument("--ordinal", type=int, required=True)
    p = sub.add_parser("build")
    for name in ("--download-dir", "--pins", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(name, required=True)
    args = parser.parse_args()
    try:
        {"select": cmd_select, "check-pins": cmd_check_pins, "check-zip": cmd_check_zip, "build": cmd_build}[args.cmd](args)
    except (dw.DicomError, ValueError) as error:
        raise SystemExit(f"error: {error}")


if __name__ == "__main__":
    main()
