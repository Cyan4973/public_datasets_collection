#!/usr/bin/env python3
"""Independent re-check of the built us4us transmit-event samples.

Usage: verify_samples.py <recipe_dir> <data_root>

* re-derives the chunk plan from files.tsv and re-resolves every chunk
  address/size from the cached HDF5 metadata blocks (us4us_plan.resolve)
* for every chunk: re-reads the stored blosc frame, re-checks its header,
  decompresses each block with the zstd CLI and, for PROBES pseudo-random
  positions, rebuilds the int16 value bit by bit straight from the bit planes
  (no use of the bulk bit-unshuffle) and compares it with the value at the
  same (event, time, receiver) position of the corresponding event sample
* recomputes every statistic and the content rules for every event (same
  exclusion policy as build: only no-transmission events may be missing),
  the sha256 and every index field
* checks tx and the receive column -> element mapping absolutely: every
  column holding a README-damaged element (column j = sorted(A(tx))[j]) must
  peak below 100 and the median column peak must reach 1000 (common.py)
* rejects events without temporal structure (mean |x[t] - x[t+1]| for the
  same receiver must be below the mean difference at an unrelated offset)
* checks the sample directory holds exactly the indexed files and that the
  manifest sample_count / total_size_bytes match the realized output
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
import us4us_plan as up  # noqa: E402
import zea_h5 as z  # noqa: E402

PROBES = 8192


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def spot_check(name: str, chunk: bytes, events: dict[int, bytes]) -> int:
    nbytes = up.CHUNK_NBYTES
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
    checked = 0
    per_event = up.N_T * up.N_RX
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
            k, offset = divmod(p, per_event)
            if k not in events:
                continue           # excluded no-transmission event
            got = int.from_bytes(events[k][2 * offset:2 * offset + 2], "little", signed=True)
            if got != value:
                fail(f"{name}: event {k} value {offset} is {got}, bit planes give {value}")
            checked += 1
    return checked


def structure_check(name: str, sample: bytes) -> None:
    v = array.array("h")
    v.frombytes(sample)
    if sys.byteorder != "little":
        v.byteswap()
    unrelated = up.N_RX * 7 + 37
    idx = range(0, len(v) - unrelated, 97)
    temporal = sum(abs(v[i] - v[i + up.N_RX]) for i in idx) / len(idx)
    other = sum(abs(v[i] - v[i + unrelated]) for i in idx) / len(idx)
    if not temporal < other:
        fail(f"{name}: no temporal structure (time-lag-1 {temporal:.1f} >= unrelated {other:.1f})")


def main(recipe_dir: Path, data_root: Path) -> int:
    plan = c.load_plan(recipe_dir, data_root)
    meta_dir = data_root / c.DOWNLOAD_REL / "meta"
    resolved = {}
    for i, entry in enumerate(up.read_files(recipe_dir / "files.tsv")):
        r = up.resolve(entry, i, meta_dir)
        for ch in r["chunks"]:
            resolved[(entry["file"], ch["slice"], ch["chunk_index"])] = (ch["addr"], ch["size"])
    for item in plan:
        if resolved[(item["file"], item["slice"], item["chunk_index"])] != (item["chunk_addr"], item["chunk_size"]):
            fail(f"{item['chunk_name']}: plan.tsv chunk location disagrees with the HDF5 chunk index")

    index_path = data_root / "index" / c.DATASET_ID / "samples.jsonl"
    rows = {}
    order = []
    for line in index_path.read_text().splitlines():
        row = json.loads(line)
        rows[row["sample_path"]] = row
        order.append(row["sample_path"])
    sample_dir = data_root / c.SAMPLE_REL
    on_disk = {f"{c.SAMPLE_REL}/{p.name}" for p in sample_dir.glob("*")}
    if on_disk != set(rows) or len(order) != len(rows):
        fail(f"sample directory and index differ: {sorted(on_disk ^ set(rows))[:5]}")

    seen, expected_order = set(), []
    kept = excluded = total_bytes = probes = 0
    damaged_cols = damaged_peak = 0
    for item in plan:
        chunk = (data_root / c.chunk_rel(item)).read_bytes()
        if len(chunk) != item["chunk_size"]:
            fail(f"{item['chunk_name']}: chunk file size")
        events: dict[int, bytes] = {}
        for k in range(up.TX_PER_CHUNK):
            rel = f"{c.SAMPLE_REL}/{c.event_name(item, k)}.bin"
            if rel in rows:
                events[k] = (data_root / rel).read_bytes()
        if len(events) < up.TX_PER_CHUNK:
            decoded = z.blosc_decode(chunk, up.CHUNK_NBYTES)
            for k in range(up.TX_PER_CHUNK):
                if k not in events:
                    stats = c.event_stats(decoded[k * up.EVENT_NBYTES:(k + 1) * up.EVENT_NBYTES])
                    if not c.is_no_transmit(stats):
                        fail(f"{c.event_name(item, k)}: missing from the index but carries a transmitted pulse")
                    excluded += 1
        probes += spot_check(item["chunk_name"], chunk, events)
        for k, sample in sorted(events.items()):
            name = c.event_name(item, k)
            rel = f"{c.SAMPLE_REL}/{name}.bin"
            if len(sample) != up.EVENT_NBYTES:
                fail(f"{name}: sample is {len(sample)} bytes, expected {up.EVENT_NBYTES}")
            stats = c.event_stats(sample)
            if c.is_no_transmit(stats):
                fail(f"{name}: kept event has no transmitted pulse")
            c.check_event(name, stats)
            col = c.check_columns(name, sample, item["tx_start"] + k)
            damaged_cols += col["damaged_columns"]
            if col["damaged_column_peak"] is not None:
                damaged_peak = max(damaged_peak, col["damaged_column_peak"])
            structure_check(name, sample)
            digest = hashlib.sha256(sample).hexdigest()
            if digest in seen:
                fail(f"{name}: duplicate payload")
            seen.add(digest)
            want = c.index_row(item, k, stats, digest, len(sample))
            if rows[rel] != want:
                diff = {key: (rows[rel].get(key), want[key]) for key in want if rows[rel].get(key) != want[key]}
                fail(f"{name}: index row differs {diff}")
            expected_order.append(rel)
            kept += 1
            total_bytes += len(sample)
    if expected_order != order:
        fail("index order differs from the plan order (file, slice, transmit)")

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == c.SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != kept or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {kept}/{total_bytes}")
    files = {rows[r]["source_file"] for r in rows}
    if len(files) != 16:
        fail(f"samples come from {len(files)} files, expected all 16 forearm files")
    print(f"VERIFY OK samples={kept} excluded={excluded} bytes={total_bytes} files={len(files)} "
          f"bitplane_probes={probes} damaged_receiver_columns={damaged_cols} "
          f"damaged_column_peak={damaged_peak}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
