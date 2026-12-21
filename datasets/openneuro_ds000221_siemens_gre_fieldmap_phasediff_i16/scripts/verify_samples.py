#!/usr/bin/env python3
"""Independently re-derive and check every emitted phasediff sample.

Does not import the build module: it re-parses each source NIfTI-1 header with
its own code, re-extracts the voxel payload, and compares it byte-for-byte with
the emitted sample, then checks index metadata, manifest totals, the duplicate
policy, and non-degeneracy.
"""
from __future__ import annotations

import array
import collections
import csv
import gzip
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "openneuro_ds000221_siemens_gre_fieldmap_phasediff_i16"
SERIES_ID = "gre_fieldmap_phasediff_i16"
NVOX = 88 * 88 * 64


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def source_payload(path: Path) -> bytes:
    raw = gzip.decompress(path.read_bytes())
    if raw[:4] == b"\x5c\x01\x00\x00":
        bo = "<"
    elif raw[:4] == b"\x00\x00\x01\x5c":
        bo = ">"
    else:
        fail(f"{path.name}: sizeof_hdr != 348")
    dim = struct.unpack(bo + "4h", raw[40:48])
    dt_bp = struct.unpack(bo + "hh", raw[70:74])
    vox_offset = int(struct.unpack(bo + "f", raw[108:112])[0])
    scl = struct.unpack(bo + "ff", raw[112:120])
    if dim != (3, 88, 88, 64) or dt_bp != (4, 16) or vox_offset != 352 or scl != (2.0, -4096.0):
        fail(f"{path.name}: header dim={dim} dt/bp={dt_bp} vox_offset={vox_offset} scl={scl}")
    body = raw[vox_offset:]
    if len(body) != 2 * NVOX:
        fail(f"{path.name}: payload {len(body)} bytes")
    vals = array.array("h", body)
    if (bo == ">") != (sys.byteorder == "big"):
        vals.byteswap()
    if sys.byteorder == "big":
        vals.byteswap()
    return vals.tobytes()


def main() -> int:
    recipe_dir, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    download_dir = data_root / "downloads" / DATASET_ID
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    series = series[0]

    with (recipe_dir / "selection.tsv").open(newline="", encoding="utf-8") as fh:
        selection = {r["key"]: r for r in csv.DictReader(fh, delimiter="\t")}
    with (recipe_dir / "excluded.tsv").open(newline="", encoding="utf-8") as fh:
        excluded = {r["key"] for r in csv.DictReader(fh, delimiter="\t")}
    if len(selection) != 618 or len(excluded) != 2 or set(selection) & excluded:
        fail("selection/exclusion tables are inconsistent")

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    duplicates = {d["key"]: d for d in stats["duplicates_skipped"]}

    emitted_keys = [r["source_key"] for r in rows]
    if len(set(emitted_keys)) != len(emitted_keys):
        fail("a source key is emitted twice")
    if set(emitted_keys) | set(duplicates) != set(selection) or set(emitted_keys) & set(duplicates):
        fail("every selected run must be emitted exactly once or recorded as a voxel duplicate")

    hashes = {}
    total_bytes = total_values = 0
    global_codes = collections.Counter()
    for n, row in enumerate(rows, 1):
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            fail(f"row {n}: wrong type metadata")
        sample = (data_root / row["sample_path"]).read_bytes()
        if len(sample) != row["sample_size_bytes"] or row["value_count"] != NVOX or len(sample) != 2 * NVOX:
            fail(f"row {n}: size/value_count mismatch")
        src = selection[row["source_key"]]
        vol = download_dir / "volumes" / Path(src["key"]).name
        if hashlib.md5(vol.read_bytes()).hexdigest() != src["md5"]:
            fail(f"row {n}: source md5 mismatch")
        if source_payload(vol) != sample:
            fail(f"row {n}: sample bytes differ from re-extracted source voxels ({vol.name})")
        digest = hashlib.sha256(sample).hexdigest()
        if digest != row["voxel_sha256"]:
            fail(f"row {n}: voxel_sha256 mismatch")
        if digest in hashes:
            fail(f"row {n}: duplicate voxel payload of {hashes[digest]}")
        hashes[digest] = row["source_key"]
        vals = array.array("h", sample)
        if sys.byteorder == "big":
            vals.byteswap()
        lo, hi = min(vals), max(vals)
        if (lo, hi) != (row["min"], row["max"]):
            fail(f"row {n}: index min/max {row['min']}/{row['max']} != stored {lo}/{hi}")
        if lo < 0 or hi > 4094 or lo == hi:
            fail(f"row {n}: stored codes {lo}..{hi} outside 0..4094 or constant")
        counts = collections.Counter(vals)
        if len(counts) < 1000:
            fail(f"row {n}: only {len(counts)} distinct codes (degenerate)")
        top = counts.most_common(1)[0][1]
        if top > 0.5 * NVOX:
            fail(f"row {n}: one code fills {top / NVOX:.1%} of the volume")
        if n % 50 == 1:
            global_codes.update(counts)
        total_bytes += len(sample)
        total_values += NVOX

    for key, dup in duplicates.items():
        vol = download_dir / "volumes" / Path(key).name
        if hashlib.sha256(source_payload(vol)).hexdigest() != dup["voxel_sha256"] or dup["voxel_sha256"] not in hashes:
            fail(f"recorded duplicate {key} is not a true voxel duplicate of an emitted sample")

    if len(rows) != series["sample_count"] or total_bytes != series["total_size_bytes"]:
        fail(f"realized {len(rows)} samples / {total_bytes} bytes != manifest "
             f"{series['sample_count']} / {series['total_size_bytes']}")
    sample_files = sorted((data_root / series["output_path"]).glob("*.bin"))
    if len(sample_files) != len(rows):
        fail(f"{len(sample_files)} .bin files on disk != {len(rows)} index rows")
    print(f"verified samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"duplicates_skipped={len(duplicates)} subjects={len({r['subject'] for r in rows})} "
          f"distinct_codes_in_subsample={len(global_codes)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
