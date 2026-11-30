#!/usr/bin/env python3
"""Independent verification of the Sentinel-3 SRAL SAR Ku waveform samples.

Re-derives every sample from its local NetCDF4 file through a second decode
path that does not use s3wf.py: the variable is located through the group's
creation-order link index (build uses the name index), chunks are inflated
with a streaming zlib decompressor, un-shuffled lane by lane into an
array('H') and placed with element (not byte) indexing.  The result must be
byte-identical to the emitted sample.  Statistics, the missing-value policy,
the index rows and the manifest totals are recomputed and compared.

Usage: verify_wf.py --data-root DIR --manifest manifest.toml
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

DATASET_ID = "mpc_sentinel3_sral_sar_ku_waveform_u16"
SERIES_ID = "s3_sral_sar_ku_waveform_20hz_u16"
BINS = 256
FILL = 0xFFFF
PEAK = 0xFFFE
EXPECTED_SAMPLES = 24
REQUIRED_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def decode_waveform(path: Path) -> tuple[array, int]:
    f = H5File(path.read_bytes())
    links = f.links(f.root_addr, index="creation_order")
    if "waveform_20_ku" not in links:
        fail(f"{path.name}: waveform_20_ku not in creation-order index")
    ds = f.dataset(links["waveform_20_ku"])
    dtype = ds["datatype"]
    if (dtype[0] & 0x0F) != 0 or (dtype[1] & 0x09) != 0 or struct.unpack_from("<I", dtype, 4)[0] != 2:
        fail(f"{path.name}: waveform_20_ku is not little-endian unsigned 16-bit")
    nrec, nbin = ds["shape"]
    if nbin != BINS:
        fail(f"{path.name}: {nbin} bins")
    crow, cbin, celem = ds["chunk_dims"]
    if celem != 2:
        fail(f"{path.name}: chunk element dimension {celem}")
    filter_ids = [entry[0] for entry in ds["filters"]]
    if filter_ids != [2, 1]:
        fail(f"{path.name}: filters {filter_ids}")
    leaves, _ = f.chunk_index(ds["chunk_btree"], 3)
    grid = array("H", bytes(2 * nrec * nbin))
    placed = set()
    per_chunk = crow * cbin
    for stored, mask, key, addr in leaves:
        if mask:
            fail(f"{path.name}: chunk {key} has filter mask {mask}")
        d = zlib.decompressobj()
        inflated = d.decompress(f.raw[addr:addr + stored]) + d.flush()
        if not d.eof or len(inflated) != 2 * per_chunk:
            fail(f"{path.name}: chunk {key} inflated to {len(inflated)} bytes")
        lo = inflated[:per_chunk]
        hi = inflated[per_chunk:]
        merged = bytearray(2 * per_chunk)
        merged[0::2] = lo
        merged[1::2] = hi
        cell = array("H")
        cell.frombytes(bytes(merged))
        if sys.byteorder != "little":
            cell.byteswap()
        r0, b0 = key[0], key[1]
        if r0 % crow or b0 % cbin or key[2] or (r0, b0) in placed or r0 >= nrec or b0 >= nbin:
            fail(f"{path.name}: bad chunk key {key}")
        placed.add((r0, b0))
        width = min(cbin, nbin - b0)
        for r in range(min(crow, nrec - r0)):
            dst = (r0 + r) * nbin + b0
            grid[dst:dst + width] = cell[r * cbin:r * cbin + width]
    need = ((nrec + crow - 1) // crow) * ((nbin + cbin - 1) // cbin)
    if len(placed) != need:
        fail(f"{path.name}: {len(placed)} chunks placed, {need} required")
    return grid, nrec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    series = series[0]
    downloads = root / "downloads" / DATASET_ID
    with open(downloads / "download_plan.tsv", encoding="utf-8") as fh:
        plan = {r["item_id"]: r for r in csv.DictReader(fh, delimiter="\t")}
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != EXPECTED_SAMPLES or len(plan) != EXPECTED_SAMPLES:
        fail(f"{len(rows)} index rows / {len(plan)} plan rows, expected {EXPECTED_SAMPLES}")
    if {r["item_id"] for r in rows} != set(plan):
        fail("index items differ from the download plan")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"{r['item_id']}.bin" for r in rows):
        fail("sample directory holds unexpected or missing files")
    platforms = {}
    total_bytes = 0
    total_values = 0
    total_fill = 0
    digests = set()
    for row in rows:
        for key in REQUIRED_KEYS:
            if key not in row:
                fail(f"index row lacks {key}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 16, "little", 2):
            fail(f"{row['item_id']}: index type fields wrong")
        sample = root / row["sample_path"]
        data = sample.read_bytes()
        if len(data) != row["sample_size_bytes"] or row["value_count"] * 2 != len(data):
            fail(f"{row['item_id']}: sample size mismatch")
        src = downloads / "nc" / f"{row['item_id']}.nc"
        if src.stat().st_size != int(plan[row["item_id"]]["size_bytes"]):
            fail(f"{row['item_id']}: source size differs from plan")
        grid, nrec = decode_waveform(src)
        if row["records"] != nrec or row["value_count"] != nrec * BINS:
            fail(f"{row['item_id']}: record count mismatch")
        expect = grid.tobytes() if sys.byteorder == "little" else None
        if expect is None:
            g2 = array("H", grid)
            g2.byteswap()
            expect = g2.tobytes()
        if expect != data:
            fail(f"{row['item_id']}: sample bytes differ from independent decode")
        digest = hashlib.sha256(data).hexdigest()
        if digest != row["sha256"] or digest in digests:
            fail(f"{row['item_id']}: sha256 mismatch or duplicate sample")
        digests.add(digest)
        # missing-value policy and degeneracy, recomputed independently
        fill = grid.count(FILL)
        if fill != row["fill_count"]:
            fail(f"{row['item_id']}: fill count {fill} != index {row['fill_count']}")
        if fill > 0.5 * len(grid):
            fail(f"{row['item_id']}: fill dominates")
        lo, hi = min(grid), max(grid)
        if lo == hi:
            fail(f"{row['item_id']}: constant sample")
        if (lo, hi) != (row["min_value"], row["max_value"]):
            fail(f"{row['item_id']}: min/max disagree with index")
        distinct = len(set(grid))
        if distinct != row["distinct_values"] or distinct < 1000:
            fail(f"{row['item_id']}: distinct values {distinct}")
        clean = peaked = empty = 0
        for r in range(nrec):
            rec = grid[r * BINS:(r + 1) * BINS]
            if FILL in rec:
                if rec.count(FILL) == BINS:
                    empty += 1
                continue
            clean += 1
            peaked += max(rec) == PEAK
        if (clean, peaked, empty) != (row["fill_free_records"], row["peak_65534_records"], row["all_fill_records"]):
            fail(f"{row['item_id']}: record statistics disagree with index")
        if clean == 0 or peaked / clean < 0.90:
            fail(f"{row['item_id']}: per-waveform 0..65534 scaling not observed ({peaked}/{clean})")
        if row["sar_mode_records"] != nrec:
            fail(f"{row['item_id']}: not every record is SAR mode ({row['sar_mode_records']}/{nrec})")
        platforms[row["platform"]] = platforms.get(row["platform"], 0) + 1
        total_bytes += len(data)
        total_values += row["value_count"]
        total_fill += fill
        print(f"ok item={row['item_id']} records={nrec} fill={fill} distinct={distinct} peaked={peaked}/{clean}", flush=True)
    if platforms != {"Sentinel-3A": 12, "Sentinel-3B": 12}:
        fail(f"platform balance {platforms}")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok samples={len(rows)} bytes={total_bytes} values={total_values} fill={total_fill}")


if __name__ == "__main__":
    main()
