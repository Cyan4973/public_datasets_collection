#!/usr/bin/env python3
"""Independent verification of the ARIA RTSTRUCT contour-x samples.

Re-derivation does not use the build's sequence walker: it locates every
ContourData (3006,0050) and NumberOfContourPoints (3006,0046) element by a raw
tag scan of the DICOM bytes (implicit or explicit VR LE), parses the DS text,
checks per-contour structure (value count divisible by 3 and equal to
3*NumberOfContourPoints, constant z), takes every third value starting at 0
(x), and byte-compares the struct-packed float64 LE result with each emitted
sample. It then re-checks non-degeneracy, the index, ingest stats, floors and
the manifest totals.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "tcia_pediatric_ct_seg_aria_rtstruct_contour_x_f64"
SERIES_ID = "aria_rtstruct_contour_x_f64"
EXPECTED_SAMPLES = 40
DS_CHARS = re.compile(rb"^[0-9+\-.eE\\ \x00]*$")
IS_CHARS = re.compile(rb"^[0-9+\- \x00]*$")
REQUIRED_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count", "float_format"}


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def transfer_syntax(data: bytes) -> str:
    i = data.find(b"\x02\x00\x10\x00UI", 132)
    if i < 0 or i > 2048:
        fail("TransferSyntaxUID not found in meta header")
    (ln,) = struct.unpack_from("<H", data, i + 6)
    return data[i + 8:i + 8 + ln].decode("ascii").rstrip("\x00 ")


def scan(data: bytes, tag: bytes, explicit: bool, vr: bytes, charset) -> list[bytes]:
    out = []
    start = 132
    while True:
        i = data.find(tag, start)
        if i < 0:
            return out
        if explicit:
            if data[i + 4:i + 6] != vr:
                start = i + 1
                continue
            (ln,) = struct.unpack_from("<H", data, i + 6)
        else:
            (ln,) = struct.unpack_from("<I", data, i + 4)
        v0 = i + 8
        if ln == 0xFFFFFFFF or v0 + ln > len(data):
            start = i + 1
            continue
        val = data[v0:v0 + ln]
        if not charset.match(val):
            start = i + 1
            continue
        out.append(val)
        start = v0 + ln


def rederive(data: bytes) -> tuple[list[float], int]:
    if data[128:132] != b"DICM":
        fail("missing DICM preamble")
    ts = transfer_syntax(data)
    if ts == "1.2.840.10008.1.2":
        explicit = False
    elif ts == "1.2.840.10008.1.2.1":
        explicit = True
    else:
        fail(f"unsupported transfer syntax {ts}")
    for needle in (b"Varian Medical Systems", b"ARIA RTM", b"4.2.7.0", b"RTSTRUCT"):
        if needle not in data[:65536]:
            fail(f"{needle!r} not found in the DICOM header region")
    cdata = scan(data, b"\x06\x30\x50\x00", explicit, b"DS", DS_CHARS)
    npts = scan(data, b"\x06\x30\x46\x00", explicit, b"IS", IS_CHARS)
    if not cdata or len(cdata) != len(npts):
        fail(f"ContourData count {len(cdata)} != NumberOfContourPoints count {len(npts)}")
    xs: list[float] = []
    for raw, nraw in zip(cdata, npts):
        parts = [p.strip(" \x00") for p in raw.decode("ascii").split("\\")]
        if any(not p for p in parts):
            fail("empty DS component")
        cv = [float(p) for p in parts]
        n = int(nraw.decode("ascii").strip(" \x00"))
        if len(cv) % 3 or len(cv) != 3 * n:
            fail(f"contour has {len(cv)} values for NumberOfContourPoints={n}")
        if any(not math.isfinite(v) for v in cv):
            fail("non-finite coordinate")
        if len(set(cv[2::3])) != 1:
            fail("z not constant within a contour")
        xs.extend(cv[0::3])
    return xs, len(cdata)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pins", required=True)
    ap.add_argument("--zip-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    with open(args.pins, encoding="utf-8", newline="") as fh:
        pins = list(csv.DictReader(fh, delimiter="\t"))
    if len(pins) != EXPECTED_SAMPLES:
        fail(f"pins={len(pins)}")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(pins):
        fail(f"index rows {len(rows)} != pins {len(pins)}")
    samples_dir = root / "samples" / DATASET_ID / SERIES_ID
    expected_files = set()
    total_bytes = total_values = 0
    counts = []
    distinct_counts = []
    for pin, row in zip(pins, rows):
        missing = REQUIRED_KEYS - set(row)
        if missing:
            fail(f"index row missing {sorted(missing)}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["float_format"]) != (DATASET_ID, SERIES_ID, "float", 64, "little", 8, "ieee754"):
            fail(f"bad type fields in {row['sample_path']}")
        if row["source_series_instance_uid"] != pin["series_instance_uid"]:
            fail(f"index order/uid mismatch at ordinal {pin['ordinal']}")
        zpath = Path(args.zip_dir) / f"{pin['ordinal']}_{pin['series_instance_uid']}.zip"
        with zipfile.ZipFile(zpath) as zf:
            dcm = [m for m in zf.infolist() if m.filename.lower().endswith(".dcm")]
            if len(dcm) != 1:
                fail(f"{zpath.name}: {len(dcm)} DICOM members")
            data = zf.read(dcm[0])
        if len(data) != int(pin["file_size"]):
            fail(f"{zpath.name}: DICOM size changed")
        dsha = hashlib.sha256(data).hexdigest()
        if pin.get("dicom_sha256") and pin["dicom_sha256"] != dsha:
            fail(f"{zpath.name}: DICOM sha256 differs from pin")
        if row["source_dicom_sha256"] != dsha:
            fail(f"{zpath.name}: index source_dicom_sha256 mismatch")
        xs, ncontours = rederive(data)
        del data
        expect = struct.pack(f"<{len(xs)}d", *xs)
        spath = root / row["sample_path"]
        actual = spath.read_bytes()
        if actual != expect:
            fail(f"{row['sample_path']}: bytes differ from independent re-derivation")
        nd = len(set(xs))
        if (row["value_count"] != len(xs) or row["sample_size_bytes"] != len(actual)
                or row["contour_count"] != ncontours or row["sha256"] != hashlib.sha256(actual).hexdigest()
                or row["min_value"] != min(xs) or row["max_value"] != max(xs) or row["distinct_values"] != nd):
            fail(f"{row['sample_path']}: index metadata mismatch")
        if nd < 1000:
            fail(f"{row['sample_path']}: only {nd} distinct x values (degenerate)")
        if max(abs(v) for v in xs) > 1000.0:
            fail(f"{row['sample_path']}: x outside +-1000 mm")
        expected_files.add(spath.name)
        counts.append(len(xs))
        distinct_counts.append(nd)
        total_values += len(xs)
        total_bytes += len(actual)
        print(f"verified {spath.name} values={len(xs)} distinct={nd}", flush=True)
    present = {p.name for p in samples_dir.iterdir()}
    if present != expected_files:
        fail(f"sample directory mismatch: extra={sorted(present - expected_files)[:5]} missing={sorted(expected_files - present)[:5]}")
    hashes = [r["sha256"] for r in rows]
    if len(set(hashes)) != len(hashes):
        fail("duplicate samples")
    counts.sort()
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    if median < 1000 or total_values < 10000:
        fail(f"below floor: median={median} total={total_values}")
    if total_bytes > 1_000_000_000:
        fail(f"primary bytes {total_bytes} exceed the 1 GB cap")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if stats["sample_count"] != len(rows) or stats["total_values"] != total_values or stats["total_size_bytes"] != total_bytes:
        fail("ingest_stats mismatch")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    print(json.dumps({"verify": "ok", "samples": len(rows), "values": total_values, "bytes": total_bytes,
                      "median_values": median, "min_values": counts[0], "max_values": counts[-1],
                      "min_distinct": min(distinct_counts)}, sort_keys=True))


if __name__ == "__main__":
    main()
