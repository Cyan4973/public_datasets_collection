#!/usr/bin/env python3
"""Independent verifier for noaa_ncei_goes16_seiss_sgps_l1b_solar_array_current_dn_u16.

Re-decodes every inventory file without the build module: the variable is
resolved through the creation-order link index (build uses the name index),
each chunk is inflated in one call and column 0 is gathered directly from the
two shuffled byte lanes (no full un-shuffle), and fill / lattice / range are
recounted from the gathered words.  Every sample is byte-compared, the
day-exclusion policy is re-applied, and index rows, ingest_stats.json and the
manifest counts must agree exactly.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5Error, H5File  # noqa: E402

DATASET_ID = "noaa_ncei_goes16_seiss_sgps_l1b_solar_array_current_dn_u16"
SERIES_ID = "goes16_solar_array_current_grp1_dn_u16"
N = 86400
U16_TYPE = bytes.fromhex("100000000200000000001000")
FILL = 0xFFFF
LICENSE_ATTR = "Unclassified data."
MAX_FILL = 0.5
MIN_DISTINCT = 10
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "date", "source_file",
              "source_variable", "fill_count", "distinct_valid", "off_lattice_count", "min", "max"}


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {message}")


def decode(raw: bytes, filename: str, date: str) -> bytes:
    f = H5File(raw)
    links = f.links(f.root_addr, "creation_order")
    attrs = f.attributes(f.root_addr)
    if (attrs.get("dataset_name"), attrs.get("platform_ID"), attrs.get("orbital_slot"), attrs.get("license")) != (
            filename, "G16", "GOES-East", LICENSE_ATTR):
        fail(f"{filename}: global dataset_name/platform_ID/orbital_slot/license attributes")
    if attrs.get("time_coverage_start") != f"{date}T00:00:00.000Z":
        fail(f"{filename}: time_coverage_start {attrs.get('time_coverage_start')!r}")
    addr = links["solar_array_current"]
    vattrs = f.attributes(addr)
    if vattrs.get("_FillValue") != [FILL] or vattrs.get("units") != "count":
        fail(f"{filename}: solar_array_current _FillValue/units")
    info = f.dataset(addr)
    if info["shape"] != (N, 4) or info["datatype"] != U16_TYPE:
        fail(f"{filename}: shape/datatype {info['shape']}")
    if [fid for fid, _fl, _v in info["filters"]] != [2, 1] or info["filters"][0][2] != (2,):
        fail(f"{filename}: filter pipeline {info['filters']}")
    if tuple(info["chunk_dims"]) != (2048, 4, 2):
        fail(f"{filename}: chunk dims {info['chunk_dims']}")
    entries, _final = f.chunk_index(info["chunk_btree"], 3)
    by_row = {}
    for size, mask, offsets, caddr in entries:
        if mask != 0 or offsets[1:] != (0, 0) or offsets[0] % 2048 or offsets[0] in by_row:
            fail(f"{filename}: chunk key {mask} {offsets}")
        by_row[offsets[0]] = (caddr, size)
    if sorted(by_row) != list(range(0, 43 * 2048, 2048)):
        fail(f"{filename}: chunk rows do not tile 0..86400")
    out = bytearray()
    for row0 in sorted(by_row):
        caddr, size = by_row[row0]
        plain = zlib.decompress(raw[caddr:caddr + size])
        if len(plain) != 2048 * 4 * 2:
            fail(f"{filename}: chunk at row {row0} inflated to {len(plain)} bytes")
        half = 2048 * 4
        lo, hi = plain[:half], plain[half:]
        take = min(2048, N - row0)
        for r in range(take):
            out.append(lo[4 * r])
            out.append(hi[4 * r])
    if len(out) != 2 * N:
        fail(f"{filename}: gathered {len(out)} bytes")
    return bytes(out)


def classify(payload: bytes) -> dict:
    words = struct.unpack(f"<{N}H", payload)
    fill = 0
    valid = []
    for w in words:
        if w == FILL:
            fill += 1
        else:
            valid.append(w)
    return {"fill": fill, "distinct": len(set(valid)), "off": sum(1 for w in valid if w & 15),
            "min": min(valid) if valid else None, "max": max(valid) if valid else None}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", required=True)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()
    data_root = Path(args.data_root)
    downloads = data_root / "downloads" / DATASET_ID / "daily"
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id")
    lines = Path(args.inventory).read_text(encoding="utf-8").splitlines()[1:]
    inventory = [line.split("\t") for line in lines]

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines()]
    by_date = {}
    for row in rows:
        if set(row) != INDEX_KEYS:
            fail(f"index row keys {sorted(row)}")
        if row["series_id"] != SERIES_ID:
            fail(f"unexpected series {row['series_id']}")
        if row["date"] in by_date:
            fail(f"duplicate index row {row['date']}")
        by_date[row["date"]] = row

    excluded = []
    kept = 0
    for number, (date, filename, size, _sha) in enumerate(inventory, 1):
        if "_g16_" not in filename:
            fail(f"{filename}: not a GOES-16 file")
        raw = (downloads / filename).read_bytes()
        if len(raw) != int(size):
            fail(f"{filename}: size {len(raw)} != {size}")
        try:
            payload = decode(raw, filename, date)
        except (H5Error, KeyError, struct.error, IndexError, zlib.error) as exc:
            fail(f"{filename}: {exc}")
        c = classify(payload)
        if c["fill"] / N > MAX_FILL or c["distinct"] < MIN_DISTINCT:
            excluded.append(date)
            if date in by_date:
                fail(f"{date}: day should be excluded but is indexed")
            continue
        kept += 1
        row = by_date.get(date)
        if row is None:
            fail(f"missing index row for {date}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{date.replace('-', '')}.u16"
        if (row["sample_path"], row["source_file"], row["source_variable"]) != (rel, filename, "solar_array_current[:,0]"):
            fail(f"{date}: index path/source fields")
        if (row["dataset_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["sample_size_bytes"], row["value_count"]) != (
                DATASET_ID, "uint", 16, "little", 2, 2 * N, N):
            fail(f"{date}: index typing fields")
        sample = (data_root / rel).read_bytes()
        if sample != payload:
            fail(f"{date}: sample bytes differ from independent decode")
        if (row["fill_count"], row["distinct_valid"], row["off_lattice_count"], row["min"], row["max"]) != (
                c["fill"], c["distinct"], c["off"], c["min"], c["max"]):
            fail(f"{date}: index fill/distinct/lattice/min/max disagree with recount")
        if c["min"] == c["max"]:
            fail(f"{date}: constant sample")
        if number % 25 == 0:
            print(f"verified {number}/{len(inventory)}")
    if kept != len(rows):
        fail(f"index has {len(rows)} rows, expected {kept}")
    files = sorted((data_root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if len(files) != kept:
        fail(f"{len(files)} sample files on disk, expected {kept}")
    others = [p.name for p in (data_root / "samples" / DATASET_ID).iterdir() if p.name != SERIES_ID]
    if others:
        fail(f"unexpected sample directories {others}")

    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if [item["date"] for item in stats["excluded_days"]] != excluded:
        fail("ingest_stats excluded_days disagree with the re-applied policy")
    declared = {s["id"]: s for s in manifest.get("series", [])}
    if set(declared) != {SERIES_ID}:
        fail(f"manifest series {sorted(declared)}")
    total = sum(row["sample_size_bytes"] for row in rows)
    if declared[SERIES_ID].get("sample_count") != len(rows) or declared[SERIES_ID].get("total_size_bytes") != total:
        fail(f"manifest sample_count/total_size_bytes {declared[SERIES_ID].get('sample_count')}/"
             f"{declared[SERIES_ID].get('total_size_bytes')} != realized {len(rows)}/{total}")
    if len({(row["min"], row["max"]) for row in rows}) < 2 or len({row["min"] for row in rows}) < 2:
        fail("degenerate series (identical per-day ranges)")
    print(f"series {SERIES_ID}: samples={len(rows)} bytes={total}")
    print(f"verify=ok days={len(inventory)} excluded={len(excluded)} {excluded} rows={len(rows)}")


if __name__ == "__main__":
    main()
