#!/usr/bin/env python3
"""Independent verifier for noaa_ncei_goes16_seiss_mpsh_l1b_diff_electron_flux_t1_e5_f32.

Re-decodes every inventory day without the build module:
  * the fetched pieces are reassembled by this file's own code (pieces are
    looked up by name, must have their exact length, and overlaps must agree);
  * variables are resolved through the creation-order link index (build uses
    the name index);
  * the telescope/band labels and the netCDF dimension ids are re-checked;
  * each DiffElectronFluxes chunk is inflated in one call and the selected
    element (row-major index 4 of the 50 per row) is gathered straight from
    the four shuffled byte lanes, with no full un-shuffle;
  * fill / NaN / zero / negative / range are recounted from the gathered
    words by bit pattern.
Every sample is byte-compared, the day-exclusion policy is re-applied, and the
index rows, ingest_stats.json and manifest counts must agree exactly.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5Error, H5File  # noqa: E402

DATASET_ID = "noaa_ncei_goes16_seiss_mpsh_l1b_diff_electron_flux_t1_e5_f32"
SERIES_ID = "goes16_mpsh_t1_e5_diff_electron_flux_f32"
N = 86400
ELEMS = 50
PICK = 4                                  # telescope 0 * 10 bands + band 4
F32_LE = bytes.fromhex("11201f000400000000002000170800177f000000")
FILL = 0xF2FC6F7C
LICENSE_ATTR = "Unclassified data."
MAX_FILL = 0.10
MIN_DISTINCT = 1000
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "float_format", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "date", "source_file", "source_variable",
              "superblock_version", "fill_count", "nan_count", "zero_count", "negative_count", "distinct_valid",
              "min", "max"}
PIECE = re.compile(r"^(head|tail)_(\d+)\.bin$|^r_(\d+)_(\d+)\.bin$")


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {message}")


def read_inventory(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines[0] != "date\tfilename\tsize_bytes\tlisting_mtime":
        fail("inventory header")
    rows = []
    for line in lines[1:]:
        date, name, size, _mtime = line.split("\t")
        if not re.fullmatch(rf"ops_seis-l1b-mpsh_g16_d{date.replace('-', '')}_v\d+-\d+-\d+\.nc", name):
            fail(f"inventory name {name}")
        rows.append({"date": date, "filename": name, "size": int(size)})
    return rows


def assemble(directory: Path, size: int) -> tuple[bytes, list[tuple[int, int]]]:
    image = bytearray(size)
    spans: list[tuple[int, int]] = []
    for path in sorted(directory.glob("*.bin")):
        m = PIECE.match(path.name)
        if not m:
            fail(f"unexpected file {path}")
        if m.group(1) == "head":
            start, length = 0, int(m.group(2))
        elif m.group(1) == "tail":
            length = int(m.group(2))
            start = size - length
        else:
            start, length = int(m.group(3)), int(m.group(4))
        data = path.read_bytes()
        if len(data) != length or start < 0 or start + length > size:
            fail(f"{path}: wrong length or position")
        for a, b in spans:
            lo, hi = max(a, start), min(b, start + length)
            if lo < hi and bytes(image[lo:hi]) != data[lo - start:hi - start]:
                fail(f"{path}: overlapping pieces disagree")
        image[start:start + length] = data
        spans.append((start, start + length))
    return bytes(image), spans


def inside(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    # chunk ranges are fetched as exact pieces or lie wholly inside the head/tail piece
    return any(a <= start and end <= b for a, b in spans)


def small_chunked(f: H5File, addr: int, spans, plain_size: int, element: int) -> bytes:
    info = f.dataset(addr)
    entries, _final = f.chunk_index(info["chunk_btree"], len(info["chunk_dims"]))
    out = bytearray()
    for size, mask, _offs, caddr in sorted(entries, key=lambda e: tuple(e[2])):
        if mask or not inside(spans, caddr, caddr + size):
            fail("small variable chunk not fetched or filtered unexpectedly")
        plain = zlib.decompress(f.raw[caddr:caddr + size])
        if len(plain) != plain_size:
            fail("small variable chunk size")
        count = len(plain) // element
        unshuffled = bytearray(len(plain))
        for lane in range(element):
            unshuffled[lane::element] = plain[lane * count:(lane + 1) * count]
        out += unshuffled
    return bytes(out)


def decode(image: bytes, spans, filename: str, date: str) -> bytes:
    f = H5File(image)
    links = f.links(f.root_addr, "creation_order")
    g = f.attributes(f.root_addr)
    if (g.get("dataset_name"), g.get("platform_ID"), g.get("orbital_slot"), g.get("license")) != (
            filename, "G16", "GOES-East", LICENSE_ATTR):
        fail(f"{filename}: global dataset_name/platform_ID/orbital_slot/license attributes")
    if g.get("time_coverage_start") != f"{date}T00:00:00.000Z" or "MPS-HI" not in str(g.get("title")):
        fail(f"{filename}: time_coverage_start/title")
    labels = small_chunked(f, links["direction_label"], spans, 5 * 11, 1)
    bands = small_chunked(f, links["energy_electron_label"], spans, 10 * 24, 1)
    if labels[0:11].rstrip(b"\x00") != b"Telescope-1" or bands[4 * 24:5 * 24].rstrip(b"\x00") != b"ElectronEnergyBand-5":
        fail(f"{filename}: telescope/band labels {labels[0:11]!r} {bands[96:120]!r}")
    # `_Netcdf4Coordinates` is an optional netCDF-C hint that some files omit; check it when
    # present (the shape (86400, 5, 10) and the labels pin the axis order either way).
    if (f.attributes(links["direction_label"]).get("_Netcdf4Coordinates", [0, 6]) != [0, 6]
            or f.attributes(links["energy_electron_label"]).get("_Netcdf4Coordinates", [1, 7]) != [1, 7]):
        fail(f"{filename}: label dimension ids")
    addr = links["DiffElectronFluxes"]
    va = f.attributes(addr)
    if (va.get("_Netcdf4Coordinates", [3, 0, 1]) != [3, 0, 1] or va.get("units") != "cm-2 sr-1 s-1 keV-1"
            or len(va.get("_FillValue", [])) != 1
            or struct.unpack("<I", struct.pack("<f", va["_FillValue"][0]))[0] != FILL):
        fail(f"{filename}: DiffElectronFluxes attributes {va}")
    info = f.dataset(addr)
    if info["shape"] != (N, 5, 10) or info["datatype"] != F32_LE:
        fail(f"{filename}: shape/datatype {info['shape']}")
    if [fid for fid, _fl, _v in info["filters"]] != [2, 1] or info["filters"][0][2] != (4,):
        fail(f"{filename}: filter pipeline {info['filters']}")
    if tuple(info["chunk_dims"]) != (2048, 5, 10, 4):
        fail(f"{filename}: chunk dims {info['chunk_dims']}")
    entries, _final = f.chunk_index(info["chunk_btree"], 4)
    by_row = {}
    for size, mask, offsets, caddr in entries:
        if mask != 0 or offsets[1:] != (0, 0, 0) or offsets[0] % 2048 or offsets[0] in by_row:
            fail(f"{filename}: chunk key {mask} {offsets}")
        by_row[offsets[0]] = (caddr, size)
    if sorted(by_row) != list(range(0, 43 * 2048, 2048)):
        fail(f"{filename}: chunk rows do not tile 0..86400")
    out = bytearray()
    lane_len = 2048 * ELEMS
    for row0 in sorted(by_row):
        caddr, size = by_row[row0]
        if not inside(spans, caddr, caddr + size):
            fail(f"{filename}: chunk at row {row0} was not fetched")
        plain = zlib.decompress(f.raw[caddr:caddr + size])
        if len(plain) != 4 * lane_len:
            fail(f"{filename}: chunk at row {row0} inflated to {len(plain)} bytes")
        take = min(2048, N - row0)
        words = bytearray(4 * take)
        for lane in range(4):
            words[lane::4] = plain[lane * lane_len + PICK:(lane + 1) * lane_len:ELEMS][:take]
        out += words
    if len(out) != 4 * N:
        fail(f"{filename}: gathered {len(out)} bytes")
    return bytes(out)


def classify(payload: bytes) -> dict:
    fill = nan = zero = neg = 0
    distinct = set()
    lo = hi = None
    for (word,) in struct.iter_unpack("<I", payload):
        if word == FILL:
            fill += 1
            continue
        exponent = (word >> 23) & 0xFF
        if exponent == 0xFF:
            if word & 0x7FFFFF:
                nan += 1
                continue
            fail("infinite value in sample")
        distinct.add(word)
        value = struct.unpack("<f", struct.pack("<I", word))[0]
        if word & 0x7FFFFFFF == 0:
            zero += 1
        elif word >> 31:
            neg += 1
        lo = value if lo is None or value < lo else lo
        hi = value if hi is None or value > hi else hi
    return {"fill": fill, "nan": nan, "zero": zero, "neg": neg, "distinct": len(distinct), "min": lo, "max": hi}


def kept(cls: dict) -> bool:
    return (cls["fill"] + cls["nan"]) / N <= MAX_FILL and cls["distinct"] >= MIN_DISTINCT


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", required=True)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()
    root = Path(args.data_root)
    rows = read_inventory(Path(args.inventory))
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_date = {item["date"]: item for item in index}
    if len(by_date) != len(index):
        fail("duplicate dates in index")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    expected_files = set()
    dropped = []
    total_fill = 0
    for number, row in enumerate(rows, 1):
        directory = root / "downloads" / DATASET_ID / "days" / row["date"].replace("-", "")
        try:
            image, spans = assemble(directory, row["size"])
            payload = decode(image, spans, row["filename"], row["date"])
        except (H5Error, KeyError, IndexError, struct.error, zlib.error, UnicodeDecodeError) as exc:
            fail(f"{row['filename']}: {exc}")
        cls = classify(payload)
        if not kept(cls):
            dropped.append(row["date"])
            if row["date"] in by_date:
                fail(f"{row['date']} should be excluded by the day policy but is indexed")
            continue
        item = by_date.get(row["date"])
        if item is None:
            fail(f"{row['date']} passes the day policy but is missing from the index")
        if set(item) != INDEX_KEYS:
            fail(f"{row['date']}: index keys {sorted(set(item) ^ INDEX_KEYS)}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['date'].replace('-', '')}.f32"
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "float",
                 "float_format": "ieee754", "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                 "sample_size_bytes": 4 * N, "value_count": N, "source_file": row["filename"],
                 "source_variable": "DiffElectronFluxes[:,0,4]"}
        for key, value in fixed.items():
            if item[key] != value:
                fail(f"{row['date']}: index {key}={item[key]!r} != {value!r}")
        counts = {"fill_count": cls["fill"], "nan_count": cls["nan"], "zero_count": cls["zero"],
                  "negative_count": cls["neg"], "distinct_valid": cls["distinct"], "min": cls["min"], "max": cls["max"]}
        for key, value in counts.items():
            if item[key] != value:
                fail(f"{row['date']}: index {key}={item[key]!r}, recount {value!r}")
        if (root / rel).read_bytes() != payload:
            fail(f"{row['date']}: sample bytes differ from the independent decode")
        expected_files.add(Path(rel).name)
        total_fill += cls["fill"]
        if number % 25 == 0:
            print(f"verified {number}/{len(rows)}")
    actual_files = {p.name for p in sample_dir.glob("*")}
    if actual_files != expected_files:
        fail(f"sample directory mismatch: extra {sorted(actual_files - expected_files)[:5]} "
             f"missing {sorted(expected_files - actual_files)[:5]}")
    if len(index) != len(expected_files):
        fail("index has rows for days that are not in the inventory")
    if len(expected_files) < 20:
        fail(f"only {len(expected_files)} samples kept")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if sorted(d["date"] for d in stats["excluded_days"]) != dropped or stats["kept_days"] != len(expected_files):
        fail("ingest_stats.json excluded/kept days disagree with the re-applied policy")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series entry")
    total = 4 * N * len(expected_files)
    if (series[0]["sample_count"], series[0]["total_size_bytes"]) != (len(expected_files), total):
        fail(f"manifest counts {series[0]['sample_count']}/{series[0]['total_size_bytes']} != "
             f"realized {len(expected_files)}/{total}")
    print(f"verify=ok samples={len(expected_files)} bytes={total} dropped={dropped} fill_values={total_fill}")


if __name__ == "__main__":
    main()
