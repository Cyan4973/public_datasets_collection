#!/usr/bin/env python3
"""Independent re-check of the built weizmann-sampl focused-transmit RF chunks.

Usage: verify_samples.py <recipe_dir> <data_root>

* re-derives the chunk plan from files.tsv, the frame rule and dropped.tsv,
  re-resolving every chunk address/size from the cached HDF5 metadata blocks
  (weizmann_plan.resolve), and compares it with plan.tsv
* every dropped frame: its chunk is kept under rejected/, and re-decoding it
  must break a content rule or reproduce the values of a kept chunk; so no
  frame was skipped without cause
* for every sample: re-reads the stored blosc frame, re-checks its header,
  decompresses each needed block with the zstd CLI and rebuilds int16 values
  bit by bit straight from the bit planes (no use of the bulk bit-unshuffle)
  for PROBES pseudo-random positions plus one whole element trace (transmit
  frame mod 15, element frame mod 128); the sample is the decoded chunk
  verbatim, so stored position p must equal sample value p
* recomputes every statistic, the content rules (same policy as build), the
  sha256 and every index field; rejects duplicate chunks
* checks the sample directory holds exactly the indexed files, that each of
  the 29 files contributes 3 chunks, and that the manifest sample_count /
  total_size_bytes match the realized output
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
import weizmann_plan as wp  # noqa: E402
import zea_h5 as z  # noqa: E402

PROBES = 8192


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def spot_check(name: str, chunk: bytes, sample: bytes, tx: int, element: int) -> int:
    nbytes = wp.CHUNK_NBYTES
    h = z.blosc_header(chunk)
    if (h["version"], h["flags"], h["typesize"], h["nbytes"], h["cbytes"]) != (2, 0x94, 2, nbytes, len(chunk)):
        fail(f"{name}: blosc header {h}")
    bs = h["blocksize"]
    nblocks = (nbytes + bs - 1) // bs
    starts = [int.from_bytes(chunk[16 + 4 * i:20 + 4 * i], "little") for i in range(nblocks)]
    rng = random.Random(name)
    positions = {rng.randrange(wp.CHUNK_VALUES) for _ in range(PROBES)}
    positions |= {tx * c.SLAB + a * wp.N_EL + element for a in range(wp.N_AX)}   # one whole element trace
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
            got = int.from_bytes(sample[2 * p:2 * p + 2], "little", signed=True)
            if got != value:
                t, rem = divmod(p, c.SLAB)
                fail(f"{name}: tx {t} axial {rem // wp.N_EL} element {rem % wp.N_EL} is {got}, bit planes give {value}")
            checked += 1
    return checked


def main(recipe_dir: Path, data_root: Path) -> int:
    download = data_root / c.DOWNLOAD_REL
    plan = c.load_plan(recipe_dir, data_root)
    dropped = wp.read_dropped(download / "dropped.tsv")
    meta_dir = download / "meta"
    expected = {}
    for entry in wp.read_files(recipe_dir / "files.tsv"):
        r = wp.resolve(entry, meta_dir, dropped.get(entry["file"], set()))
        for ch in r["chunks"]:
            expected[(entry["file"], ch["frame"])] = (ch["base_frame"], ch["addr"], ch["size"])
    got = {(i["file"], i["frame"]): (i["base_frame"], i["chunk_addr"], i["chunk_size"]) for i in plan}
    if got != expected:
        fail("plan.tsv disagrees with the frame rule / HDF5 chunk index")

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

    seen: dict[str, str] = {}
    expected_order = []
    total_bytes = probes = 0
    per_file: dict[str, int] = {}
    for item in plan:
        rel = f"{c.SAMPLE_REL}/{c.sample_name(item)}"
        if rel not in rows:
            fail(f"{item['chunk_name']}: planned chunk missing from the index")
        chunk = (data_root / c.chunk_rel(item)).read_bytes()
        if len(chunk) != item["chunk_size"]:
            fail(f"{item['chunk_name']}: chunk file size")
        sample = (data_root / rel).read_bytes()
        if len(sample) != wp.CHUNK_NBYTES:
            fail(f"{item['chunk_name']}: sample is {len(sample)} bytes, expected {wp.CHUNK_NBYTES}")
        probes += spot_check(item["chunk_name"], chunk, sample, item["frame"] % wp.TX_PER_CHUNK,
                             item["frame"] % wp.N_EL)
        st = c.chunk_stats(sample)
        c.check_chunk(item["chunk_name"], st)
        digest = hashlib.sha256(sample).hexdigest()
        if digest in seen:
            fail(f"{item['chunk_name']}: duplicate payload")
        seen[digest] = item["chunk_name"]
        want = c.index_row(item, st, digest, len(sample))
        if rows[rel] != want:
            diff = {k: (rows[rel].get(k), want[k]) for k in want if rows[rel].get(k) != want[k]}
            fail(f"{item['chunk_name']}: index row differs {diff}")
        expected_order.append(rel)
        total_bytes += len(sample)
        per_file[item["file"]] = per_file.get(item["file"], 0) + 1
    if expected_order != order:
        fail("index order differs from the plan order (files.tsv order, base frame)")
    if len(per_file) != wp.N_FILES or any(v != len(wp.FRACTIONS) for v in per_file.values()):
        fail(f"not every one of the {wp.N_FILES} files contributes {len(wp.FRACTIONS)} chunks")

    n_dropped = 0
    for name, frames in sorted(dropped.items()):
        for frame in sorted(frames):
            cname = c.chunk_name(name, frame)
            path = download / "rejected" / f"{cname}.blosc"
            if not path.is_file():
                fail(f"dropped frame {cname}: rejected chunk missing")
            decoded = z.blosc_decode(path.read_bytes(), wp.CHUNK_NBYTES)
            problems = c.rule_problems(c.chunk_stats(decoded))
            if not problems and hashlib.sha256(decoded).hexdigest() not in seen:
                fail(f"dropped frame {cname} passes every content rule and duplicates no kept chunk")
            n_dropped += 1

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s.get("role", "primary") == "primary"]
    if len(series) != 1 or series[0]["id"] != c.SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(order) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(order)}/{total_bytes}")
    fallback = sum(i["frame"] != i["base_frame"] for i in plan)
    print(f"VERIFY OK samples={len(order)} bytes={total_bytes} files={len(per_file)} "
          f"bitplane_probes={probes} dropped_frames={n_dropped} fallback_samples={fallback}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
