#!/usr/bin/env python3
"""Independent re-check of the built ULMShare IQ samples.

Usage: verify_samples.py <recipe_dir> <data_root>

* re-derives the frame plan from acquisitions.tsv and re-resolves every
  chunk address/size from the cached HDF5 metadata blocks (zea_plan.resolve)
* for every sample: re-reads the stored blosc chunk, re-checks its header,
  decompresses each block with the zstd CLI and, for 4096 pseudo-random
  positions per frame, rebuilds the int16 value bit by bit straight from the
  bit planes (no use of the bulk bit-unshuffle) and compares it with the
  sample
* recomputes every statistic and the content rules (same missing-value and
  exclusion policy as build), the sha256, and every index field
* checks the sample directory holds exactly the indexed files and that the
  manifest sample_count / total_size_bytes match the realized output
* rejects frames that are not axially structured (mean |x[i] - x[i+256]|,
  same element one axial sample deeper, must be below mean |x[i] - x[i+37]|)
"""
from __future__ import annotations

import array
import hashlib
import json
import random
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402
import zea_h5 as z  # noqa: E402
import zea_plan as zp  # noqa: E402

PROBES = 4096


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def spot_check(name: str, chunk: bytes, sample: bytes, nbytes: int) -> None:
    h = z.blosc_header(chunk)
    if (h["version"], h["flags"], h["typesize"], h["nbytes"], h["cbytes"]) != (2, 0x94, 2, nbytes, len(chunk)):
        fail(f"{name}: blosc header {h}")
    bs = h["blocksize"]
    nblocks = (nbytes + bs - 1) // bs
    starts = [int.from_bytes(chunk[16 + 4 * i:20 + 4 * i], "little") for i in range(nblocks)]
    rng = random.Random(name)
    positions = sorted(rng.randrange(nbytes // 2) for _ in range(PROBES))
    by_block: dict[int, list[int]] = {}
    for p in positions:
        by_block.setdefault(p * 2 // bs, []).append(p)
    for block, plist in by_block.items():
        start = starts[block]
        block_len = min(bs, nbytes - block * bs)
        csize = int.from_bytes(chunk[start:start + 4], "little")
        payload = chunk[start + 4:start + 4 + csize]
        shuffled = payload if csize == block_len else z.zstd_decompress(payload)
        if len(shuffled) != block_len:
            fail(f"{name}: block {block} decompressed to {len(shuffled)} bytes")
        n = block_len // 2
        plane = n // 8
        for p in plist:
            e = p - block * bs // 2
            value = 0
            for bitpos in range(16):
                byte = shuffled[bitpos * plane + e // 8]
                value |= ((byte >> (e % 8)) & 1) << bitpos
            if value >= 32768:
                value -= 65536
            got = int.from_bytes(sample[2 * p:2 * p + 2], "little", signed=True)
            if got != value:
                fail(f"{name}: value {p} is {got}, bit planes give {value}")


def structure_check(name: str, sample: bytes) -> None:
    v = array.array("h")
    v.frombytes(sample)
    if sys.byteorder != "little":
        v.byteswap()
    idx = range(0, len(v) - 256, 97)
    axial = sum(abs(v[i] - v[i + 256]) for i in idx) / len(idx)
    other = sum(abs(v[i] - v[i + 37]) for i in idx) / len(idx)
    if not axial < other:
        fail(f"{name}: no axial structure (lag-256 {axial:.1f} >= lag-37 {other:.1f})")


def main(recipe_dir: Path, data_root: Path) -> int:
    plan = c.load_plan(recipe_dir, data_root)
    meta_dir = data_root / c.DOWNLOAD_REL / "meta"
    resolved = {}
    for acq in zp.read_acquisitions(recipe_dir / "acquisitions.tsv"):
        r = zp.resolve(acq, meta_dir)
        for ch in r["chunks"]:
            resolved[(acq["file"], ch["frame"])] = (ch["addr"], ch["size"])
    for item in plan:
        if resolved[(item["file"], item["frame"])] != (item["chunk_addr"], item["chunk_size"]):
            fail(f"{item['name']}: plan.tsv chunk location disagrees with the HDF5 chunk index")

    index_path = data_root / "index" / c.DATASET_ID / "samples.jsonl"
    rows = {}
    for line in index_path.read_text().splitlines():
        row = json.loads(line)
        rows[row["sample_path"]] = row
    sample_dir = data_root / c.SAMPLE_REL
    on_disk = {f"{c.SAMPLE_REL}/{p.name}" for p in sample_dir.glob("*")}
    if on_disk != set(rows):
        fail(f"sample directory and index differ: {sorted(on_disk ^ set(rows))[:5]}")

    seen, kept, excluded = set(), 0, 0
    total_bytes = 0
    for item in plan:
        rel = f"{c.SAMPLE_REL}/{item['name']}.bin"
        chunk = (data_root / c.chunk_rel(item)).read_bytes()
        if len(chunk) != item["chunk_size"]:
            fail(f"{item['name']}: chunk file size")
        if rel not in rows:
            # must be an exclusion under the shared rule
            stats = c.frame_stats(z.blosc_decode(chunk, item["chunk_nbytes"]), item["n_ax"])
            if not stats["dead_elements"]:
                fail(f"{item['name']}: missing from the index but has no dead receive element")
            excluded += 1
            continue
        sample = (data_root / rel).read_bytes()
        if len(sample) != item["chunk_nbytes"]:
            fail(f"{item['name']}: sample is {len(sample)} bytes, expected {item['chunk_nbytes']}")
        spot_check(item["name"], chunk, sample, item["chunk_nbytes"])
        structure_check(item["name"], sample)
        stats = c.frame_stats(sample, item["n_ax"])
        if stats["dead_elements"]:
            fail(f"{item['name']}: kept frame has dead receive elements {stats['dead_elements']}")
        c.check_degenerate(item["name"], stats)
        digest = hashlib.sha256(sample).hexdigest()
        if digest in seen:
            fail(f"{item['name']}: duplicate payload")
        seen.add(digest)
        want = c.index_row(item, stats, digest, len(sample))
        if rows[rel] != want:
            diff = {k: (rows[rel].get(k), want[k]) for k in want if rows[rel].get(k) != want[k]}
            fail(f"{item['name']}: index row differs {diff}")
        kept += 1
        total_bytes += len(sample)

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == c.SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != kept or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {kept}/{total_bytes}")
    if kept < 5:
        fail("fewer than 5 samples")
    print(f"VERIFY OK samples={kept} excluded={excluded} bytes={total_bytes} "
          f"acquisitions={len({rows[r]['acquisition'] for r in rows})}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
