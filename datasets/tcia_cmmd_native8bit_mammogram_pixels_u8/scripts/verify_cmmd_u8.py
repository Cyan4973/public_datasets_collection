#!/usr/bin/env python3
"""Independent re-derivation of the CMMD uint8 mammogram samples.

Does not use the build's structural DICOM walker. Instead it relies on the
fact that Pixel Data is the final element: the sample must equal the last
2294*1914 bytes of each DICOM file, preceded by an exact (7FE0,0010) OB
header, and the pixel schema tags are re-read by a naive tag-pattern scan of
the header region that rejects ambiguous matches.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import tomllib
import zipfile

DATASET_ID = "tcia_cmmd_native8bit_mammogram_pixels_u8"
SERIES_ID = "cmmd_mammogram_pixel_u8"
ROWS, COLUMNS = 2294, 1914
N = ROWS * COLUMNS
PIXEL_HEADER = struct.pack("<HH", 0x7FE0, 0x0010) + b"OB\0\0" + struct.pack("<I", N)
LONG_VR = {b"OB", b"OD", b"OF", b"OL", b"OV", b"OW", b"SQ", b"SV", b"UC", b"UN", b"UR", b"UT", b"UV"}


def fail(message: str) -> None:
    raise SystemExit(f"verify failed: {message}")


def naive_values(header: bytes, tag: tuple[int, int]) -> set[bytes]:
    pattern = struct.pack("<HH", *tag)
    found = set()
    start = 132
    while True:
        at = header.find(pattern, start)
        if at < 0:
            return found
        start = at + 1
        if at % 2:
            continue
        vr = header[at + 4:at + 6]
        if len(vr) != 2 or not all(65 <= b <= 90 for b in vr):
            continue
        if vr in LONG_VR:
            length = struct.unpack_from("<I", header, at + 8)[0]
            value = header[at + 12:at + 12 + length] if length != 0xFFFFFFFF else b""
        else:
            length = struct.unpack_from("<H", header, at + 6)[0]
            value = header[at + 8:at + 8 + length]
        if vr == b"US" and length == 2:
            found.add(value)
        elif vr != b"US" and 0 < length <= 128:
            found.add(value.rstrip(b"\0 "))


def one(header: bytes, tag: tuple[int, int]) -> bytes:
    values = naive_values(header, tag)
    if len(values) != 1:
        fail(f"tag {tag[0]:04X},{tag[1]:04X} ambiguous or missing: {values}")
    return next(iter(values))


def main() -> None:
    ap = argparse.ArgumentParser()
    for name in ("--download-dir", "--pins", "--samples-dir", "--index", "--manifest", "--data-root"):
        ap.add_argument(name, required=True)
    args = ap.parse_args()
    download_dir = Path(args.download_dir)
    samples_dir = Path(args.samples_dir)
    data_root = Path(args.data_root)

    with open(args.pins, encoding="utf-8") as handle:
        pins = list(csv.DictReader((l for l in handle if not l.startswith("#")), delimiter="\t"))
    if len(pins) != 36 or len({p["series_instance_uid"] for p in pins}) != 36:
        fail("pin file does not list 36 distinct series")

    with open(args.index, encoding="utf-8") as handle:
        index = [json.loads(line) for line in handle if line.strip()]

    expected_entries = []
    pixel_hashes = set()
    for pin in pins:
        ordinal, uid = int(pin["ordinal"]), pin["series_instance_uid"]
        count, file_size = int(pin["image_count"]), int(pin["file_size_bytes"])
        archive = download_dir / "series" / f"{ordinal:02d}_{uid}.zip"
        inventory = json.loads((download_dir / "inventory" / f"{ordinal:02d}_{uid}.json").read_text(encoding="utf-8"))
        with zipfile.ZipFile(archive) as zf:
            names = sorted(zf.namelist())
            want = sorted([f"{k:08d}.dcm" for k in range(1, count + 1)] + ["md5hashes.csv"])
            if names != want:
                fail(f"{archive.name} members {names}")
            md5 = {r["Filename"]: r["MD5Hash"].strip().lower()
                   for r in csv.DictReader(io.StringIO(zf.read("md5hashes.csv").decode("ascii")))}
            dicoms = [(name, zf.read(name)) for name in want if name.endswith(".dcm")]
        if sum(len(d) for _, d in dicoms) != file_size:
            fail(f"{archive.name} DICOM bytes differ from catalog FileSize")
        inv = {r["member"]: r for r in inventory["records"]}
        for name, data in dicoms:
            if hashlib.md5(data).hexdigest() != md5.get(name):
                fail(f"{archive.name}:{name} server MD5 mismatch")
            if hashlib.sha256(data).hexdigest() != inv[name]["dicom_sha256"]:
                fail(f"{archive.name}:{name} differs from download inventory")
            if data[128:132] != b"DICM":
                fail(f"{name}: no DICM preamble")
            pixel = data[-N:]
            if data[-N - 12:-N] != PIXEL_HEADER:
                fail(f"{archive.name}:{name} Pixel Data is not a final {N}-byte OB element")
            header = data[:-N - 12]
            checks = {
                (0x0002, 0x0010): b"1.2.840.10008.1.2.1",
                (0x0008, 0x0016): b"1.2.840.10008.5.1.4.1.1.1.2",
                (0x0008, 0x0060): b"MG",
                (0x0008, 0x0068): b"FOR PRESENTATION",
                (0x0020, 0x000E): uid.encode(),
                (0x0028, 0x0004): b"MONOCHROME2",
                (0x0028, 0x2110): b"00",
                (0x0028, 0x0002): struct.pack("<H", 1),
                (0x0028, 0x0010): struct.pack("<H", ROWS),
                (0x0028, 0x0011): struct.pack("<H", COLUMNS),
                (0x0028, 0x0100): struct.pack("<H", 8),
                (0x0028, 0x0101): struct.pack("<H", 8),
                (0x0028, 0x0102): struct.pack("<H", 7),
                (0x0028, 0x0103): struct.pack("<H", 0),
            }
            for tag, value in checks.items():
                if one(header, tag) != value:
                    fail(f"{archive.name}:{name} tag {tag[0]:04X},{tag[1]:04X} deviates")
            laterality = one(header, (0x0020, 0x0062)).decode()
            sop_uid = one(header, (0x0008, 0x0018)).decode()

            sample = samples_dir / f"s{ordinal:02d}_{name[:-4]}.bin"
            if sample.read_bytes() != pixel:
                fail(f"{sample.name} differs from DICOM Pixel Data tail")
            histogram = Counter(pixel)
            runs = sum(1 for _ in re.finditer(rb"(.)\1*", pixel, re.S))
            digest = hashlib.sha256(pixel).hexdigest()
            if digest in pixel_hashes:
                fail(f"duplicate image {sample.name}")
            pixel_hashes.add(digest)
            if len(histogram) < 64 or runs - 1 < 100_000 or N - histogram[0] < 100_000:
                fail(f"{sample.name} is constant or degenerate")
            expected_entries.append({
                "bit_width": 8,
                "dataset_id": DATASET_ID,
                "distinct_values": len(histogram),
                "element_size_bytes": 1,
                "endianness": "little",
                "image_laterality": laterality,
                "maximum": max(histogram),
                "minimum": min(histogram),
                "natural_record_kind": "complete_dicom_mammogram_pixel_plane",
                "numeric_kind": "uint",
                "role": "primary",
                "sample_axes": ["image_row", "image_column"],
                "sample_path": sample.relative_to(data_root).as_posix(),
                "sample_shape": [ROWS, COLUMNS],
                "sample_size_bytes": N,
                "series_id": SERIES_ID,
                "sha256": digest,
                "source_field": "Pixel Data (7FE0,0010)",
                "source_member": name,
                "source_series_instance_uid": uid,
                "source_sop_instance_uid": sop_uid,
                "transition_count": runs - 1,
                "value_count": N,
                "zero_count": histogram[0],
            })

    if index != expected_entries:
        for got, want in zip(index, expected_entries):
            if got != want:
                diff = {k: (got.get(k), want.get(k)) for k in set(got) | set(want) if got.get(k) != want.get(k)}
                fail(f"index row differs from independent decode: {diff}")
        fail(f"index has {len(index)} rows, independent decode {len(expected_entries)}")
    on_disk = sorted(p.name for p in samples_dir.glob("*"))
    if on_disk != sorted(Path(e["sample_path"]).name for e in expected_entries):
        fail("sample directory holds files outside the index")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    total = sum(e["sample_size_bytes"] for e in expected_entries)
    if series[0]["sample_count"] != len(expected_entries) or series[0]["total_size_bytes"] != total:
        fail(f"manifest counts differ: realized {len(expected_entries)} samples, {total} bytes")
    zeros = sum(e["zero_count"] for e in expected_entries)
    print(
        f"verify_ok series={len(pins)} images={len(expected_entries)} primary_bytes={total} "
        f"zero_fraction={zeros / total:.4f} laterality_L={sum(e['image_laterality'] == 'L' for e in expected_entries)}"
    )


if __name__ == "__main__":
    main()
