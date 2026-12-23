#!/usr/bin/env python3
"""Independent re-check of the built twente-cavitation passive receive frames.

Usage: verify_samples.py <recipe_dir> <data_root>

* re-derives the frame plan from files.tsv and re-resolves every chunk
  address/size from the cached HDF5 metadata blocks (twente_plan.resolve)
* for every chunk: re-reads the stored blosc frame, re-checks its header,
  decompresses each needed block with the zstd CLI and rebuilds int16 values
  bit by bit straight from the bit planes (no use of the bulk bit-unshuffle
  or of the build's transposition) for PROBES pseudo-random positions plus
  one whole element trace (element = frame mod 128); stored position
  p = axial * 128 + element must equal sample value element * 16384 + axial
* recomputes every statistic, the content rules (same policy as build: every
  planned frame must be present, nothing is excluded), the sha256 and every
  index field; rejects duplicate frames
* checks the sample directory holds exactly the indexed files, that every
  one of the 19 files contributes the same 6 frames, and that the manifest
  sample_count / total_size_bytes match the realized output
"""
from __future__ import annotations

import hashlib
import json
import random
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402
import twente_plan as tp  # noqa: E402
import zea_h5 as z  # noqa: E402

PROBES = 8192


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def spot_check(name: str, chunk: bytes, sample: bytes, element: int) -> int:
    nbytes = tp.CHUNK_NBYTES
    h = z.blosc_header(chunk)
    if (h["version"], h["flags"], h["typesize"], h["nbytes"], h["cbytes"]) != (2, 0x94, 2, nbytes, len(chunk)):
        fail(f"{name}: blosc header {h}")
    bs = h["blocksize"]
    nblocks = (nbytes + bs - 1) // bs
    starts = [int.from_bytes(chunk[16 + 4 * i:20 + 4 * i], "little") for i in range(nblocks)]
    rng = random.Random(name)
    positions = {rng.randrange(tp.FRAME_VALUES) for _ in range(PROBES)}
    positions |= {a * tp.N_EL + element for a in range(tp.N_AX)}       # one whole element trace
    by_block: dict[int, list[int]] = {}
    for p in sorted(positions):
        by_block.setdefault(p * 2 // bs, []).append(p)
    checked = 0
    for block, plist in by_block.items():
        start = starts[block]
        block_len = min(bs, nbytes - block * bs)
        csize = int.from_bytes(chunk[start:start + 4], "little")
        payload = chunk[start + 4:start + 4 + csize]
        shuffled = payload if csize == block_len else z.zstd_decompress(payload)
        if len(shuffled) != block_len:
            fail(f"{name}: block {block} decompressed to {len(shuffled)} bytes")
        plane = block_len // 2 // 8
        for p in plist:
            e = p - block * bs // 2
            value = 0
            for bitpos in range(16):
                value |= ((shuffled[bitpos * plane + e // 8] >> (e % 8)) & 1) << bitpos
            if value >= 32768:
                value -= 65536
            axial, el = divmod(p, tp.N_EL)
            off = 2 * (el * tp.N_AX + axial)
            got = int.from_bytes(sample[off:off + 2], "little", signed=True)
            if got != value:
                fail(f"{name}: element {el} axial {axial} is {got}, bit planes give {value}")
            checked += 1
    return checked


def main(recipe_dir: Path, data_root: Path) -> int:
    plan = c.load_plan(recipe_dir, data_root)
    meta_dir = data_root / c.DOWNLOAD_REL / "meta"
    resolved = {}
    for entry in tp.read_files(recipe_dir / "files.tsv"):
        r = tp.resolve(entry, meta_dir)
        for ch in r["chunks"]:
            resolved[(entry["file"], ch["frame"])] = (ch["addr"], ch["size"])
    for item in plan:
        if resolved[(item["file"], item["frame"])] != (item["chunk_addr"], item["chunk_size"]):
            fail(f"{item['chunk_name']}: plan.tsv chunk location disagrees with the HDF5 chunk index")

    index_path = data_root / "index" / c.DATASET_ID / "samples.jsonl"
    rows, order = {}, []
    for line in index_path.read_text().splitlines():
        row = json.loads(line)
        rows[row["sample_path"]] = row
        order.append(row["sample_path"])
    sample_dir = data_root / c.SAMPLE_REL
    on_disk = {f"{c.SAMPLE_REL}/{p.name}" for p in sample_dir.glob("*")}
    if on_disk != set(rows) or len(order) != len(rows):
        fail(f"sample directory and index differ: {sorted(on_disk ^ set(rows))[:5]}")

    seen, expected_order = set(), []
    total_bytes = probes = 0
    per_file: dict[str, list[int]] = {}
    low = []
    for item in plan:
        rel = f"{c.SAMPLE_REL}/{c.sample_name(item)}"
        if rel not in rows:
            fail(f"{item['chunk_name']}: planned frame missing from the index")
        chunk = (data_root / c.chunk_rel(item)).read_bytes()
        if len(chunk) != item["chunk_size"]:
            fail(f"{item['chunk_name']}: chunk file size")
        sample = (data_root / rel).read_bytes()
        if len(sample) != tp.CHUNK_NBYTES:
            fail(f"{item['chunk_name']}: sample is {len(sample)} bytes, expected {tp.CHUNK_NBYTES}")
        probes += spot_check(item["chunk_name"], chunk, sample, item["frame"] % tp.N_EL)
        st = c.frame_stats(sample)
        c.check_frame(item["chunk_name"], st)
        digest = hashlib.sha256(sample).hexdigest()
        if digest in seen:
            fail(f"{item['chunk_name']}: duplicate payload")
        seen.add(digest)
        want = c.index_row(item, st, digest, len(sample))
        if rows[rel] != want:
            diff = {k: (rows[rel].get(k), want[k]) for k in want if rows[rel].get(k) != want[k]}
            fail(f"{item['chunk_name']}: index row differs {diff}")
        expected_order.append(rel)
        total_bytes += len(sample)
        per_file.setdefault(item["file"], []).append(item["frame"])
        if item["pressure_kpa"] <= 75:
            low.append(st)
    if expected_order != order:
        fail("index order differs from the plan order (files.tsv order, frame)")
    if len(per_file) != tp.N_FILES or any(sorted(v) != list(tp.FRAMES) for v in per_file.values()):
        fail(f"not every one of the {tp.N_FILES} files contributes frames {tp.FRAMES}")

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s.get("role", "primary") == "primary"]
    if len(series) != 1 or series[0]["id"] != c.SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(order) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(order)}/{total_bytes}")
    low_desc = (f"low_pressure_frames={len(low)} stdev={min(x['stdev'] for x in low)}..{max(x['stdev'] for x in low)} "
                f"distinct>={min(x['distinct'] for x in low)}") if low else "low_pressure_frames=0"
    print(f"VERIFY OK samples={len(order)} bytes={total_bytes} files={len(per_file)} "
          f"bitplane_probes={probes} {low_desc}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
