#!/usr/bin/env python3
"""Wyko OPD (Bruker Vision / Contour GT) reader, API resolver, and builder.

Pure standard library.  Sub-commands:

  resolve   check publication licenses and map pinned topographies to the
            signed datafile URLs found in freshly fetched surface JSON
  check     validate one downloaded .OPD payload (structure + Raw block)
  build     emit the unscaled float32 Raw block of every pinned map

OPD layout (little-endian): a 2-byte header, then a directory of 24-byte
entries <16s name, int16 type, int32 size, uint16 flags>.  The first entry is
"Directory" whose size is 24 * entry_count (the directory itself, which starts
at byte 2).  Data blocks follow the directory back to back, in directory
order, each occupying exactly `size` bytes; empty entries have size 0.  A
type-3 array block starts with int16 xsize, int16 ysize, int16 elemsize and is
followed by xsize*ysize elements; for the "Raw" block elemsize 4 means
float32.  The array is stored as xsize consecutive runs of ysize values.
Invalid pixels carry the OPD bad-value sentinel 0x7f000000 (1.7014118e38).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
from pathlib import Path

DATASET_ID = "contact_engineering_bjp_in625_wyko_opd_height_f32"
XSIZE = 1280
YSIZE = 960
VALUES = XSIZE * YSIZE
RAW_BLOCK_SIZE = 6 + 4 * VALUES
SENTINEL_BITS = 0x7F000000
MAX_INVALID_FRACTION = 0.5
MIN_DISTINCT_VALID = 10_000

PUBLICATIONS = {207: 3907, 208: 3908, 209: 3909, 210: 3910, 211: 3911, 212: 3912, 213: 3913, 214: 3914}
EXPECTED_LICENSE = "ccby-4.0"
INSTRUMENT = "Bruker Contour GT-I"

# Objective -> (series id, expected Magnification block, expected Wavelength
# block in nm per raw unit, contact.engineering size_x rounded to 3 places).
OBJECTIVES = {
    "2p5x": ("bjp_in625_vsi_2p5x_raw_height_f32", 2.494, 72.1038, 1.925),
    "10x": ("bjp_in625_vsi_10x_raw_height_f32", 10.171, 73.7611, 471.93),
    "50x": ("bjp_in625_vsi_50x_raw_height_f32", 50.351, 78.5926, 95.331),
}


class OPDError(ValueError):
    pass


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    for row in rows:
        for key in ("publication_id", "surface_id", "topography_id", "datafile_id", "size_bytes"):
            row[key] = int(row[key])
    return rows


def local_name(row: dict) -> str:
    return f"{row['topography_id']}_{row['filename']}"


def parse_directory(buf: bytes) -> list[tuple[str, int, int, int]]:
    """Return [(name, type, size, offset)] for every non-empty block."""
    if len(buf) < 26:
        raise OPDError("file too short for an OPD directory")
    name, btype, size, _flags = struct.unpack_from("<16shiH", buf, 2)
    if name.rstrip(b"\0") != b"Directory" or size <= 0 or size % 24:
        raise OPDError(f"first directory entry is not a valid 'Directory' ({name!r}, size {size})")
    count = size // 24
    if 2 + size > len(buf):
        raise OPDError("directory exceeds file size")
    blocks = []
    offset = 2 + size
    for index in range(1, count):
        raw_name, btype, bsize, _flags = struct.unpack_from("<16shiH", buf, 2 + 24 * index)
        if bsize < 0:
            raise OPDError(f"negative block size at entry {index}")
        if bsize == 0:
            continue
        blocks.append((raw_name.split(b"\0", 1)[0].decode("latin-1"), btype, bsize, offset))
        offset += bsize
    if offset != len(buf):
        raise OPDError(f"directory block sizes end at {offset}, file has {len(buf)} bytes")
    return blocks


def _wyko_string(raw: bytes) -> str:
    # Type-15 string records: 0x12 0x01 <len byte> <ascii>.
    if len(raw) >= 3 and raw[0] == 0x12 and raw[1] == 0x01:
        return raw[3 : 3 + raw[2]].decode("latin-1")
    return raw.rstrip(b"\0").decode("latin-1", "replace")


def parse_opd(buf: bytes) -> dict:
    blocks = parse_directory(buf)
    by_name: dict[str, tuple[int, int, int]] = {}
    for name, btype, size, offset in blocks:
        by_name.setdefault(name, (btype, size, offset))
    if "Raw" not in by_name:
        raise OPDError("no Raw block")
    btype, size, offset = by_name["Raw"]
    if btype != 3 or size != RAW_BLOCK_SIZE:
        raise OPDError(f"Raw block type {btype} size {size}, expected type 3 size {RAW_BLOCK_SIZE}")
    xsize, ysize, elem = struct.unpack_from("<hhh", buf, offset)
    if (xsize, ysize, elem) != (XSIZE, YSIZE, 4):
        raise OPDError(f"Raw header {(xsize, ysize, elem)}, expected {(XSIZE, YSIZE, 4)}")
    meta: dict = {"raw_offset": offset + 6, "raw_xsize": xsize, "raw_ysize": ysize, "raw_elemsize": elem}
    for key in ("Wavelength", "Magnification", "Pixel_size", "Aspect"):
        if key not in by_name or by_name[key][:2] != (7, 4):
            raise OPDError(f"missing float block {key}")
        meta[key] = struct.unpack_from("<f", buf, by_name[key][2])[0]
    for key in ("DataSetName", "MeasMode", "DataKind", "Date", "Time"):
        if key in by_name:
            btype, size, off = by_name[key]
            meta[key] = _wyko_string(buf[off : off + size])
    if "TimeStamp" in by_name:
        btype, size, off = by_name["TimeStamp"]
        meta["TimeStamp"] = buf[off : off + size].hex()
    if "Mult" in by_name:
        raise OPDError("unexpected Mult block (raw scaling would differ)")
    return meta


def raw_stats(buf: bytes, raw_offset: int) -> dict:
    words = struct.unpack_from(f"<{VALUES}I", buf, raw_offset)
    floats = struct.unpack_from(f"<{VALUES}f", buf, raw_offset)
    invalid = 0
    lo = math.inf
    hi = -math.inf
    distinct = set()
    for word, value in zip(words, floats):
        if word == SENTINEL_BITS:
            invalid += 1
            continue
        if not math.isfinite(value) or abs(value) >= 1e37:
            raise OPDError(f"non-sentinel invalid value bits=0x{word:08x}")
        if value < lo:
            lo = value
        if value > hi:
            hi = value
        if len(distinct) <= MIN_DISTINCT_VALID:
            distinct.add(word)
    return {
        "invalid_count": invalid,
        "invalid_fraction": invalid / VALUES,
        "valid_min": lo if invalid < VALUES else None,
        "valid_max": hi if invalid < VALUES else None,
        "distinct_valid_at_least": len(distinct),
    }


def check_map(stats: dict) -> None:
    if stats["invalid_fraction"] > MAX_INVALID_FRACTION:
        raise OPDError(f"invalid fraction {stats['invalid_fraction']:.4f} exceeds {MAX_INVALID_FRACTION}")
    if stats["valid_min"] is None or not stats["valid_max"] > stats["valid_min"]:
        raise OPDError("constant or empty valid range")
    if stats["distinct_valid_at_least"] < MIN_DISTINCT_VALID:
        raise OPDError(f"only {stats['distinct_valid_at_least']} distinct valid values")


def cmd_resolve(args: argparse.Namespace) -> int:
    api = Path(args.api_dir)
    sources = read_sources(Path(args.sources))
    for pub, surface in PUBLICATIONS.items():
        data = json.loads((api / f"publication_{pub}.json").read_text(encoding="utf-8"))
        if data.get("id") != pub or data.get("license") != EXPECTED_LICENSE:
            raise SystemExit(f"publication {pub}: license {data.get('license')!r} != {EXPECTED_LICENSE!r}")
        if not str(data.get("surface", "")).rstrip("/").endswith(f"/surface/{surface}"):
            raise SystemExit(f"publication {pub}: surface {data.get('surface')!r} != {surface}")
        print(f"publication {pub} license={data['license']} doi={data.get('doi_name')} surface={surface}")
    topo: dict[int, dict] = {}
    for pub, surface in PUBLICATIONS.items():
        data = json.loads((api / f"surface_{surface}.json").read_text(encoding="utf-8"))
        if not str(data.get("publication", "")).rstrip("/").endswith(f"/publication/{pub}"):
            raise SystemExit(f"surface {surface}: publication {data.get('publication')!r} != {pub}")
        for item in data.get("topography_set", []):
            topo[int(item["id"])] = dict(item, _surface=surface, _publication=pub)
    out = ["topography_id\tlocal_name\tsize_bytes\tmd5\turl"]
    for row in sources:
        item = topo.get(row["topography_id"])
        if item is None:
            raise SystemExit(f"topography {row['topography_id']} not found in surface JSON")
        datafile = item.get("datafile") or {}
        problems = []
        if item["_surface"] != row["surface_id"] or item["_publication"] != row["publication_id"]:
            problems.append("surface/publication")
        if item.get("datafile_format") != "opd":
            problems.append(f"format {item.get('datafile_format')!r}")
        if item.get("instrument_name") != INSTRUMENT:
            problems.append(f"instrument {item.get('instrument_name')!r}")
        if (item.get("resolution_x"), item.get("resolution_y")) != (XSIZE, YSIZE):
            problems.append("resolution")
        if datafile.get("id") != row["datafile_id"] or datafile.get("filename") != row["filename"]:
            problems.append(f"datafile {datafile.get('id')}/{datafile.get('filename')!r}")
        if item.get("name") != row["topography_name"]:
            problems.append(f"name {item.get('name')!r}")
        expected_size_x = OBJECTIVES[row["objective"]][3]
        if round(float(item.get("size_x") or 0), 3) != expected_size_x:
            problems.append(f"size_x {item.get('size_x')}")
        url = datafile.get("file") or ""
        if not url.startswith("https://"):
            problems.append("no https datafile URL")
        if problems:
            raise SystemExit(f"topography {row['topography_id']}: {', '.join(problems)}")
        out.append(f"{row['topography_id']}\t{local_name(row)}\t{row['size_bytes']}\t{row['md5']}\t{url}")
    Path(args.plan).write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"resolved {len(sources)} pinned topographies")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    buf = Path(args.file).read_bytes()
    try:
        meta = parse_opd(buf)
        stats = raw_stats(buf, meta["raw_offset"])
        check_map(stats)
    except OPDError as exc:
        print(f"invalid OPD payload {args.file}: {exc}", file=sys.stderr)
        return 1
    print(
        f"opd_ok file={Path(args.file).name} wavelength={meta['Wavelength']:.4f} "
        f"mag={meta['Magnification']:.3f} invalid_fraction={stats['invalid_fraction']:.6f}"
    )
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples_root = Path(args.samples_dir)
    sources = read_sources(Path(args.sources))
    rows_out = []
    maps = []
    timestamps: dict[str, str] = {}
    wavelengths: dict[str, set] = {}
    for row in sources:
        objective = row["objective"]
        series_id, mag_expected, wl_expected, _ = OBJECTIVES[objective]
        path = downloads / local_name(row)
        buf = path.read_bytes()
        if len(buf) != row["size_bytes"]:
            raise SystemExit(f"{path.name}: size {len(buf)} != pinned {row['size_bytes']}")
        if hashlib.md5(buf).hexdigest() != row["md5"]:
            raise SystemExit(f"{path.name}: md5 mismatch")
        try:
            meta = parse_opd(buf)
            stats = raw_stats(buf, meta["raw_offset"])
            check_map(stats)
        except OPDError as exc:
            raise SystemExit(f"{path.name}: {exc}")
        if abs(meta["Magnification"] - mag_expected) > 0.01:
            raise SystemExit(f"{path.name}: Magnification {meta['Magnification']} != {mag_expected} ({objective})")
        if abs(meta["Wavelength"] - wl_expected) > 0.001:
            raise SystemExit(f"{path.name}: Wavelength {meta['Wavelength']} != {wl_expected} ({objective})")
        if meta.get("MeasMode") != "VSI" or meta.get("DataKind") != "Surface Height":
            raise SystemExit(f"{path.name}: MeasMode {meta.get('MeasMode')!r} DataKind {meta.get('DataKind')!r}")
        wavelengths.setdefault(objective, set()).add(struct.pack("<f", meta["Wavelength"]).hex())
        stamp = meta.get("TimeStamp")
        if not stamp:
            raise SystemExit(f"{path.name}: missing TimeStamp")
        if stamp in timestamps:
            raise SystemExit(f"{path.name}: same acquisition TimeStamp as {timestamps[stamp]} (duplicate export)")
        timestamps[stamp] = path.name
        raw = buf[meta["raw_offset"] : meta["raw_offset"] + 4 * VALUES]
        out_dir = samples_root / series_id
        out_dir.mkdir(parents=True, exist_ok=True)
        # Upstream names use "25x_" for some 2.5x maps; lead with the objective.
        location = Path(row["topography_name"]).stem.lower().split("_", 1)[-1]
        out_path = out_dir / f"{objective}_pub{row['publication_id']}_topo{row['topography_id']}_{location}.f32le"
        tmp = out_path.with_suffix(".part")
        tmp.write_bytes(raw)
        os.replace(tmp, out_path)
        sha = hashlib.sha256(raw).hexdigest()
        rel = out_path.relative_to(data_root).as_posix()
        rows_out.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": series_id,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 32,
                "endianness": "little",
                "float_format": "ieee754",
                "element_size_bytes": 4,
                "sample_size_bytes": len(raw),
                "value_count": VALUES,
                "shape": [XSIZE, YSIZE],
                "axes": ["x_column", "y_row_fastest"],
                "objective": objective,
                "publication_id": row["publication_id"],
                "surface_id": row["surface_id"],
                "topography_id": row["topography_id"],
                "source_file": row["filename"],
                "source_md5": row["md5"],
                "wavelength_nm_per_raw_unit": meta["Wavelength"],
                "pixel_size_mm": meta["Pixel_size"],
                "magnification": meta["Magnification"],
                "acquisition_date": meta.get("Date"),
                "acquisition_time": meta.get("Time"),
                "invalid_sentinel_bits": "0x7f000000",
                "invalid_count": stats["invalid_count"],
                "invalid_fraction": round(stats["invalid_fraction"], 8),
                "valid_min": stats["valid_min"],
                "valid_max": stats["valid_max"],
                "sha256": sha,
            }
        )
        maps.append(rows_out[-1])
        print(
            f"map {rel} objective={objective} wl={meta['Wavelength']:.4f} invalid={stats['invalid_count']} "
            f"({stats['invalid_fraction']:.4%}) range=[{stats['valid_min']:.3f},{stats['valid_max']:.3f}]"
        )
    for objective, bits in wavelengths.items():
        if len(bits) != 1:
            raise SystemExit(f"objective {objective}: Wavelength scaling differs within the set: {sorted(bits)}")
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    rows_out.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows_out), encoding="utf-8")
    summary: dict = {"dataset_id": DATASET_ID, "maps": len(rows_out), "series": {}}
    for r in rows_out:
        s = summary["series"].setdefault(
            r["series_id"], {"samples": 0, "bytes": 0, "values": 0, "invalid_values": 0, "wavelength_nm_per_raw_unit": r["wavelength_nm_per_raw_unit"]}
        )
        s["samples"] += 1
        s["bytes"] += r["sample_size_bytes"]
        s["values"] += r["value_count"]
        s["invalid_values"] += r["invalid_count"]
    for s in summary["series"].values():
        s["invalid_fraction"] = s["invalid_values"] / s["values"]
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("resolve")
    p.add_argument("--sources", required=True)
    p.add_argument("--api-dir", required=True)
    p.add_argument("--plan", required=True)
    p = sub.add_parser("check")
    p.add_argument("file")
    p = sub.add_parser("build")
    p.add_argument("--sources", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--data-root", required=True)
    args = parser.parse_args()
    return {"resolve": cmd_resolve, "check": cmd_check, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
