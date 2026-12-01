#!/usr/bin/env python3
"""Independent re-check of the built NuevoSono IVUS RF frame samples.

Usage: verify_samples.py <recipe_dir> <data_root>

* re-derives the frame plan from acquisitions.tsv and re-resolves every
  chunk address/size from the cached HDF5 metadata blocks (zea_plan.resolve)
* for every sample: re-reads its stored blosc chunks, re-checks each header,
  zstd-decompresses blocks and, for 4096 pseudo-random positions per frame,
  rebuilds the float32 bit pattern bit by bit straight from the 32 bit planes
  (no use of the bulk bit-unshuffle) and compares it with the sample
* checks that everything dropped past row n_tx of the last chunk is HDF5
  chunk padding: the tail of the boundary block is zero in all 32 bit planes
  and every later block decompresses to zeros
* recomputes every statistic and the content rules (same exclusion and
  missing-value policy as build), the sha256, and every index field
* checks RF structure: adjacent samples are closer than samples half a
  30 MHz carrier period apart (lag 1 vs lag 16 at 1 GHz), and every frame
  shows the transducer ring-down (mean |x| over the first 128 samples of the
  A-lines exceeds 3x the mean over samples 4096-8191)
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
import zea_h5 as z  # noqa: E402
import zea_plan as zp  # noqa: E402

PROBES = 4096
CHUNK_VALUES = zp.CHUNK_ROWS * zp.N_AX


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


class ChunkView:
    def __init__(self, name: str, blob: bytes) -> None:
        h = z.blosc_header(blob)
        if (h["version"], h["flags"], h["typesize"], h["nbytes"], h["cbytes"]) != \
                (2, 0x94, 4, zp.CHUNK_NBYTES, len(blob)):
            fail(f"{name}: blosc header {h}")
        self.name, self.blob, self.bs = name, blob, h["blocksize"]
        if self.bs % 32 or zp.CHUNK_NBYTES % self.bs:
            fail(f"{name}: blocksize {self.bs}")
        self.cache: dict[int, bytes] = {}

    def shuffled(self, block: int) -> bytes:
        if block not in self.cache:
            start = int.from_bytes(self.blob[16 + 4 * block:20 + 4 * block], "little")
            csize = int.from_bytes(self.blob[start:start + 4], "little")
            payload = self.blob[start + 4:start + 4 + csize]
            raw = payload if csize == self.bs else z.zstd_decompress(payload)
            if len(raw) != self.bs:
                fail(f"{self.name}: block {block} decompressed to {len(raw)} bytes")
            self.cache[block] = raw
        return self.cache[block]

    def value_bits(self, element: int) -> int:
        per_block = self.bs // 4
        block, e = divmod(element, per_block)
        planes = self.shuffled(block)
        plane = per_block // 8
        value = 0
        for bitpos in range(32):   # plane (byte b, bit k) = 8b + k = bit position in the LE word
            value |= ((planes[bitpos * plane + e // 8] >> (e % 8)) & 1) << bitpos
        return value

    def check_padding(self, valid_rows: int) -> None:
        per_block = self.bs // 4
        first = valid_rows * zp.N_AX
        if first >= CHUNK_VALUES:
            return
        block, e = divmod(first, per_block)
        plane = per_block // 8
        if e % 8:
            fail(f"{self.name}: padding boundary not byte aligned in the bit planes")
        if e:
            planes = self.shuffled(block)
            for bitpos in range(32):
                tail = planes[bitpos * plane + e // 8:(bitpos + 1) * plane]
                if tail.count(0) != len(tail):
                    fail(f"{self.name}: non-zero data past row {valid_rows} in bit plane {bitpos}")
            block += 1
        for b in range(block, CHUNK_VALUES // per_block):
            raw = self.shuffled(b)
            if raw.count(0) != len(raw):
                fail(f"{self.name}: block {b} past row {valid_rows} is not zero padding")


def spot_check(item: dict, chunks: list[ChunkView], sample: bytes) -> None:
    n = item["n_tx"] * zp.N_AX
    rng = random.Random(item["name"])
    for p in sorted(rng.randrange(n) for _ in range(PROBES)):
        ci, e = divmod(p, CHUNK_VALUES)
        want = chunks[ci].value_bits(e)
        got = int.from_bytes(sample[4 * p:4 * p + 4], "little")
        if got != want:
            fail(f"{item['name']}: value {p} has bits {got:08x}, bit planes give {want:08x}")


def structure_check(name: str, sample: bytes, n_tx: int) -> None:
    v = array.array("f")
    v.frombytes(sample)
    if sys.byteorder != "little":
        v.byteswap()
    idx = range(0, len(v) - 16, 61)
    lag1 = sum(abs(v[i + 1] - v[i]) for i in idx) / len(idx)
    lag16 = sum(abs(v[i + 16] - v[i]) for i in idx) / len(idx)
    if not lag1 < lag16:
        fail(f"{name}: no carrier structure (lag-1 {lag1:.4g} >= lag-16 {lag16:.4g})")
    head = tail = 0.0
    nh = nt = 0
    for line in range(0, n_tx, 5):
        base = line * zp.N_AX
        head += sum(abs(x) for x in v[base:base + 128])
        nh += 128
        seg = v[base + 4096:base + zp.N_AX:7]
        tail += sum(abs(x) for x in seg)
        nt += len(seg)
    if not head / nh > 3 * tail / nt:
        fail(f"{name}: no transducer ring-down (head {head / nh:.4g} vs tail {tail / nt:.4g})")


def main(recipe_dir: Path, data_root: Path) -> int:
    plan = c.load_plan(recipe_dir, data_root)
    meta_dir = data_root / c.DOWNLOAD_REL / "meta"
    resolved = {}
    for acq in zp.read_acquisitions(recipe_dir / "acquisitions.tsv"):
        r = zp.resolve(acq, meta_dir)
        for ch in r["chunks"]:
            resolved[(acq["file"], ch["frame"], ch["row0"])] = (ch["addr"], ch["size"], ch["valid_rows"])
    for item in plan:
        for ch in item["chunks"]:
            if resolved[(item["file"], item["frame"], ch["row0"])] != (ch["addr"], ch["size"], ch["valid_rows"]):
                fail(f"{item['name']}: plan.tsv chunk row {ch['row0']} disagrees with the HDF5 chunk index")

    index_path = data_root / "index" / c.DATASET_ID / "samples.jsonl"
    rows = {}
    for line in index_path.read_text().splitlines():
        row = json.loads(line)
        rows[row["sample_path"]] = row
    sample_dir = data_root / c.SAMPLE_REL
    on_disk = {f"{c.SAMPLE_REL}/{p.name}" for p in sample_dir.glob("*")}
    if on_disk != set(rows):
        fail(f"sample directory and index differ: {sorted(on_disk ^ set(rows))[:5]}")

    seen, kept, excluded, total_bytes = set(), 0, 0, 0
    for item in plan:
        rel = f"{c.SAMPLE_REL}/{item['name']}.bin"
        views = []
        for ch in item["chunks"]:
            blob = (data_root / ch["rel"]).read_bytes()
            if len(blob) != ch["size"]:
                fail(f"{item['name']}: chunk file {ch['rel']} size")
            views.append(ChunkView(f"{item['name']}_r{ch['row0']}", blob))
        if rel not in rows:
            # must be an exclusion under the shared rule
            frame = b"".join(z.blosc_decode(v.blob, zp.CHUNK_NBYTES, zp.TYPESIZE, prefix=ch["valid_rows"] * zp.ROW_BYTES)
                             for v, ch in zip(views, item["chunks"]))
            stats = c.frame_stats(frame, item["n_tx"])
            if stats["nonfinite"] or not stats["dead_lines"]:
                fail(f"{item['name']}: missing from the index but has no constant A-line")
            excluded += 1
            continue
        sample = (data_root / rel).read_bytes()
        if len(sample) != item["n_tx"] * zp.ROW_BYTES:
            fail(f"{item['name']}: sample is {len(sample)} bytes, expected {item['n_tx'] * zp.ROW_BYTES}")
        spot_check(item, views, sample)
        views[-1].check_padding(item["chunks"][-1]["valid_rows"])
        structure_check(item["name"], sample, item["n_tx"])
        stats = c.frame_stats(sample, item["n_tx"])
        if stats["nonfinite"] or stats["dead_lines"]:
            fail(f"{item['name']}: kept frame has NaN/Inf or constant A-lines")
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
        print(f"ok {item['name']} n_tx={item['n_tx']} distinct={stats['distinct']}", flush=True)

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
