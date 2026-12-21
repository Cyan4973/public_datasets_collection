#!/usr/bin/env python3
"""Independent verification of the Sentinel-3 SR_2_LAN OCOG elevation samples.

Re-derives every sample from its local NetCDF4 file on a second decode path
that does not use s3lan.py: the variable is located through the root group's
creation-order link index (build uses the name index), the attributes are
re-read and re-checked, chunks are inflated with a streaming zlib
decompressor, un-shuffled lane by lane into an array('i') and placed with
element (not byte) indexing.  Fill values (2147483647) are dropped exactly as
build does, and the result must be byte-identical to the emitted sample.
Statistics, the missing-value policy, degeneracy checks, the index rows,
plan coverage, platform balance and the manifest totals are recomputed.

Usage: verify_lan.py --data-root DIR --recipe-dir DIR
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5File  # noqa: E402  (metadata walk only)

DATASET_ID = "mpc_sentinel3_sral_lan_ocog_20hz_surface_elevation_i32"
SERIES_ID = "s3_sral_lan_ocog_elevation_20hz_i32"
FILL = 0x7FFFFFFF
EXPECTED_SAMPLES = 240
REQUIRED_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def decode_elevation(path: Path) -> tuple[array, str]:
    f = H5File(path.read_bytes())
    links = f.links(f.root_addr, index="creation_order")
    if "elevation_ocog_20_ku" not in links:
        fail(f"{path.name}: elevation_ocog_20_ku not in creation-order index")
    addr = links["elevation_ocog_20_ku"]
    ds = f.dataset(addr)
    dtype = ds["datatype"]
    # class 0 fixed-point, byte-order bit 0 clear (little), signed bit 3 set, size 4
    if (dtype[0] & 0x0F) != 0 or (dtype[1] & 0x01) != 0 or (dtype[1] & 0x08) == 0 \
            or struct.unpack_from("<I", dtype, 4)[0] != 4:
        fail(f"{path.name}: elevation_ocog_20_ku is not little-endian signed 32-bit")
    attrs = f.attributes(addr)
    if attrs.get("_FillValue") != [FILL] or attrs.get("scale_factor") != [1e-4] or attrs.get("add_offset") != [0.0]:
        fail(f"{path.name}: packing attributes {attrs.get('_FillValue')} {attrs.get('scale_factor')} {attrs.get('add_offset')}")
    gattrs = f.attributes(f.root_addr)
    product = gattrs.get("product_name", "")
    if not str(product).endswith("_O_NT_004.SEN3"):
        fail(f"{path.name}: product {product!r} is not baseline 004 NT")
    if len(ds["shape"]) != 1:
        fail(f"{path.name}: rank {len(ds['shape'])}")
    (nrec,) = ds["shape"]
    crow, celem = ds["chunk_dims"]
    if celem != 4:
        fail(f"{path.name}: chunk element dimension {celem}")
    if [entry[0] for entry in ds["filters"]] != [2, 1]:
        fail(f"{path.name}: filters {ds['filters']}")
    leaves, _ = f.chunk_index(ds["chunk_btree"], 2)
    grid = array("i", bytes(4 * nrec))
    placed = set()
    for stored, mask, key, caddr in leaves:
        if mask:
            fail(f"{path.name}: chunk {key} has filter mask {mask}")
        d = zlib.decompressobj()
        inflated = d.decompress(f.raw[caddr:caddr + stored]) + d.flush()
        if not d.eof or len(inflated) != 4 * crow:
            fail(f"{path.name}: chunk {key} inflated to {len(inflated)} bytes")
        merged = bytearray(4 * crow)
        for lane in range(4):
            merged[lane::4] = inflated[lane * crow:(lane + 1) * crow]
        cell = array("i")
        cell.frombytes(bytes(merged))
        if sys.byteorder != "little":
            cell.byteswap()
        r0 = key[0]
        if r0 % crow or key[1] or r0 in placed or r0 >= nrec:
            fail(f"{path.name}: bad chunk key {key}")
        placed.add(r0)
        take = min(crow, nrec - r0)
        grid[r0:r0 + take] = cell[:take]
    if len(placed) != (nrec + crow - 1) // crow:
        fail(f"{path.name}: {len(placed)} chunks placed for {nrec} records")
    return grid, str(product)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    series = series[0]
    with open(recipe / "sources.tsv", encoding="utf-8") as fh:
        plan_rows = list(csv.DictReader(fh, delimiter="\t"))
    plan = {r["item_id"]: r for r in plan_rows}
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != EXPECTED_SAMPLES or len(plan) != EXPECTED_SAMPLES:
        fail(f"{len(rows)} index rows / {len(plan)} plan rows, expected {EXPECTED_SAMPLES}")
    if [r["item_id"] for r in rows] != [r["item_id"] for r in plan_rows]:
        fail("index rows differ from the plan (items or order)")
    keys = {(r["platform"], r["cycle"], r["relative_orbit"], r["orbit_state"]) for r in plan_rows}
    if len(keys) != len(plan_rows):
        fail("plan holds the same half-orbit twice")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    if on_disk != sorted(f"{r['item_id']}.bin" for r in rows):
        fail("sample directory holds unexpected or missing files")
    platforms: dict[str, int] = {}
    total_bytes = total_values = total_fill = 0
    digests = set()
    flagged = 0
    for row in rows:
        item = row["item_id"]
        for key in REQUIRED_KEYS:
            if key not in row:
                fail(f"index row lacks {key}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            fail(f"{item}: index type fields wrong")
        data = (root / row["sample_path"]).read_bytes()
        if len(data) != row["sample_size_bytes"] or row["value_count"] * 4 != len(data):
            fail(f"{item}: sample size mismatch")
        src = root / "downloads" / DATASET_ID / "nc" / f"{item}.nc"
        if src.stat().st_size != int(plan[item]["size_bytes"]):
            fail(f"{item}: source size differs from plan")
        grid, product = decode_elevation(src)
        if product != plan[item]["url"].split("/")[-2] or product != row["product_name"]:
            fail(f"{item}: product name {product!r} disagrees with plan/index")
        nrec = len(grid)
        kept = array("i", [v for v in grid if v != FILL])
        fill = nrec - len(kept)
        expect = kept
        if sys.byteorder != "little":
            expect = array("i", kept)
            expect.byteswap()
        if expect.tobytes() != data:
            fail(f"{item}: sample bytes differ from independent decode")
        digest = hashlib.sha256(data).hexdigest()
        if digest != row["sha256"] or digest in digests:
            fail(f"{item}: sha256 mismatch or duplicate sample")
        digests.add(digest)
        if FILL in kept:
            fail(f"{item}: fill value present in output")
        if (row["records"], row["fill_count"], row["value_count"]) != (nrec, fill, len(kept)):
            fail(f"{item}: record/fill/value counts disagree with index")
        if len(kept) < 1000:
            fail(f"{item}: only {len(kept)} fill-free values")
        if fill > 0.5 * nrec:
            fail(f"{item}: fill dominates ({fill}/{nrec})")
        lo, hi = min(kept), max(kept)
        if lo == hi:
            fail(f"{item}: constant sample")
        if (lo, hi) != (row["min_value"], row["max_value"]):
            fail(f"{item}: min/max disagree with index")
        distinct = len(set(kept))
        if distinct != row["distinct_values"] or distinct < 1000:
            fail(f"{item}: distinct values {distinct}")
        above = sum(1 for v in kept if v > 10_000_000)
        if above != row["above_1000m_count"] or (above / len(kept) < 0.05) != row["low_ice_flag"]:
            fail(f"{item}: above-1000 m count/flag disagree with index")
        flagged += row["low_ice_flag"]
        platforms[row["platform"]] = platforms.get(row["platform"], 0) + 1
        total_bytes += len(data)
        total_values += len(kept)
        total_fill += fill
        print(f"ok item={item} records={nrec} kept={len(kept)} fill={fill} distinct={distinct} "
              f"above_1000m={above / len(kept):.3f}", flush=True)
    if platforms != {"Sentinel-3A": 120, "Sentinel-3B": 120}:
        fail(f"platform balance {platforms}")
    if flagged > EXPECTED_SAMPLES // 4:
        fail(f"{flagged} samples flagged as low-ice (> 25%): selection is not ice-dominated")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok samples={len(rows)} bytes={total_bytes} values={total_values} dropped_fill={total_fill} "
          f"low_ice_flagged={flagged}")


if __name__ == "__main__":
    main()
