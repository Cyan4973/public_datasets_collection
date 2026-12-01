#!/usr/bin/env python3
"""Independent verifier for openneuro_ds006812_slaser_mrs_twix_fid_f32.

Shares no code with twix_mrs.py. It re-walks every stored MDH chain with its
own reader (counting the water reference, the 32 metabolite transients and
the ACQEND), re-strips the MDH and the 32 channel headers from every
downloaded readout block, and compares the result byte-for-byte with the
emitted sample, the sample index, the ingest statistics and the manifest.
Missing-value policy is the same as build: nothing is dropped or imputed;
non-finite values and degenerate channels are fatal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import tomllib

DATASET_ID = "openneuro_ds006812_slaser_mrs_twix_fid_f32"
SERIES_ID = "slaser_metab_fid_coil_uncombined_f32"
N_FILES = 90
AVES = (4, 12, 20, 28)
NCH, NS = 32, 4096
CH_BLOCK = 32 + NS * 8
DMA = 192 + NCH * CH_BLOCK
SAMPLE_BYTES = NCH * NS * 8
SAMPLE_VALUES = SAMPLE_BYTES // 4
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(message: str) -> None:
    raise SystemExit(f"verify failed: {message}")


def walk_chain(mdh: bytes, header_length: int, meas_length: int) -> dict[int, int]:
    """Return Ave -> chain position of every metabolite readout."""
    if len(mdh) % 192:
        fail("MDH file length")
    pos = header_length
    water = 0
    metab: dict[int, int] = {}
    n = len(mdh) // 192
    for i in range(n):
        rec = mdh[192 * i:192 * (i + 1)]
        word = int.from_bytes(rec[0:4], "little")
        mask = int.from_bytes(rec[40:48], "little")
        dma = word & ((1 << 25) - 1)
        counters = struct.unpack("<14H", rec[52:80])
        if int.from_bytes(rec[8:12], "little") != i + 1:
            fail("scan counter sequence")
        if mask & 1:
            if i != n - 1:
                fail("ACQEND not last")
            pos += dma
            break
        if dma != DMA or struct.unpack("<HH", rec[48:52]) != (NS, NCH):
            fail("readout geometry in chain")
        if mask & ~((1 << 3) | (1 << 28) | (1 << 29)) or not mask & (1 << 3):
            fail(f"unexpected eval-info mask {mask:#x}")
        if any(v for j, v in enumerate(counters) if j not in (1, 5)):
            fail("non-zero loop counters besides Ave/Phs")
        ave, phs = counters[1], counters[5]
        if phs == 0:
            water += 1
            if metab:
                fail("water reference after metabolite loop")
        elif phs == 1:
            if ave in metab:
                fail("repeated Ave")
            metab[ave] = i
        else:
            fail("Phs counter")
        pos += dma
    else:
        fail("chain without ACQEND")
    if pos != meas_length:
        fail("chain length differs from measurement length")
    if water != 1 or sorted(metab) != list(range(32)):
        fail(f"chain has {water} water refs and Ave set {sorted(metab)}")
    return metab


def strip_readout(block: bytes, mdh_rec: bytes, ave: int) -> tuple[bytes, list[int]]:
    if len(block) != DMA or block[:192] != mdh_rec:
        fail("readout block size or MDH mismatch")
    counters = struct.unpack("<14H", block[52:80])
    if counters[1] != ave or counters[5] != 1:
        fail("readout is not the expected metabolite transient")
    scan = block[8:12]
    out = bytearray()
    chans = []
    for c in range(NCH):
        p = 192 + c * CH_BLOCK
        if int.from_bytes(block[p:p + 4], "little") >> 8 != CH_BLOCK or block[p + 8:p + 12] != scan:
            fail("channel header")
        chans.append(int.from_bytes(block[p + 24:p + 26], "little"))
        out += block[p + 32:p + CH_BLOCK]
    if len(set(chans)) != NCH:
        fail("channel ids")
    return bytes(out), chans


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe = Path(args.recipe_dir)
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = {s["id"]: s for s in manifest["series"]}[SERIES_ID]

    selection = [line.split("\t") for line in (recipe / "selection.tsv").read_text().splitlines()[1:] if line]
    if len(selection) != N_FILES or any("_metab_" not in r[0] for r in selection):
        fail("selection.tsv")

    rows = [json.loads(line) for line in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(rows) != N_FILES * len(AVES) or len(by_path) != len(rows):
        fail(f"index rows {len(rows)}")

    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if len(on_disk) != len(rows):
        fail("sample directory holds stray files")

    hashes = set()
    total_bytes = 0
    gmin, gmax = math.inf, -math.inf
    corrections = 0
    for key, version_id, _size, _etag in selection:
        stem = Path(key).stem
        meta = json.loads((dl / "meta" / f"{stem}.json").read_text())
        if meta["key"] != key or meta.get("version_id") != version_id:
            fail(f"meta identity for {stem}")
        corrections += meta["meas_offset"] != meta["raid_offset"]
        mdh = (dl / "mdh" / f"{stem}.mdh").read_bytes()
        metab = walk_chain(mdh, meta["header_length"], meta["meas_length"])
        for ave in AVES:
            block = (dl / "readouts" / f"{stem}_ave{ave:02d}.twixro").read_bytes()
            pos = metab[ave]
            payload, chans = strip_readout(block, mdh[192 * pos:192 * (pos + 1)], ave)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}_ave{ave:02d}.f32"
            row = by_path.get(rel)
            if row is None:
                fail(f"index lacks {rel}")
            stored = (root / rel).read_bytes()
            if stored != payload:
                fail(f"{rel} differs from the re-derived readout payload")
            expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                      "numeric_kind": "float", "bit_width": 32, "endianness": "little",
                      "element_size_bytes": 4, "sample_size_bytes": SAMPLE_BYTES,
                      "value_count": SAMPLE_VALUES}
            for k in INDEX_KEYS:
                if row.get(k) != expect[k]:
                    fail(f"index field {k} for {rel}")
            if row.get("float_format") != "ieee754" or row.get("transient_index") != ave \
                    or row.get("source_key") != key or row.get("channel_ids") != chans:
                fail(f"index provenance for {rel}")
            values = struct.unpack(f"<{SAMPLE_VALUES}f", stored)
            if not all(math.isfinite(v) for v in values):
                fail(f"non-finite value in {rel}")
            for c in range(NCH):
                ch = values[c * NS * 2:(c + 1) * NS * 2]
                if len(set(ch)) < 1000 or min(ch) == max(ch):
                    fail(f"degenerate channel {c} in {rel}")
            lo, hi = min(values), max(values)
            if row.get("min") != lo or row.get("max") != hi:
                fail(f"index min/max for {rel}")
            digest = hashlib.sha256(stored).hexdigest()
            if row.get("sha256") != digest or digest in hashes:
                fail(f"sha256 duplicate or mismatch for {rel}")
            hashes.add(digest)
            total_bytes += len(stored)
            gmin, gmax = min(gmin, lo), max(gmax, hi)

    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} "
             f"vs realized {len(rows)}/{total_bytes}")
    if series.get("role") != "primary" or series.get("bit_width") != 32 or series.get("numeric_kind") != "float":
        fail("manifest series typing")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    if stats["samples"] != len(rows) or stats["total_bytes"] != total_bytes \
            or stats["min"] != gmin or stats["max"] != gmax:
        fail("ingest_stats.json disagrees")
    print(f"verify ok: {len(rows)} samples from {N_FILES} files, {total_bytes} bytes, "
          f"range [{gmin:.4g}, {gmax:.4g}], {corrections} file(s) with relocated header")


if __name__ == "__main__":
    main()
