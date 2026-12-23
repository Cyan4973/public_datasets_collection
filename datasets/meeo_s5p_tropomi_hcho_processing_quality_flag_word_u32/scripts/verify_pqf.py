#!/usr/bin/env python3
"""Independent verification of the built samples.

Differences from the build path (s5p_pqf.py build):
* the granule is re-materialized as a sparse temporary file of the full
  object size (pinned ranges written at their offsets, holes read as zeros)
  and parsed through ``mmap`` with the real ``struct`` module, instead of the
  in-memory range view + struct shim;
* groups are resolved through the link creation-order index, not the name
  index;
* chunks are inflated with a streaming ``zlib.decompressobj`` in 64 KiB
  pieces;
* the sample is checked in the forward-shuffle direction: for every valid
  row of every chunk, byte k of each written word (sample_row[k::4]) must
  equal the slice of inflated byte plane k, and padded rows of the edge chunk
  must not appear in the sample;
* statistics and the content rule are recomputed from ``array('I')``.
Also re-checks range SHA-256s, index rows, file set and manifest totals.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import mmap
import os
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
import s5p_pqf as P  # noqa: E402  (constants, pinned range table)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def inflate_stream(stored: bytes, expected: int) -> bytes:
    d = zlib.decompressobj()
    parts = []
    for i in range(0, len(stored), 65536):
        parts.append(d.decompress(stored[i:i + 65536]))
    parts.append(d.flush())
    if not d.eof or d.unused_data:
        fail("chunk deflate stream not cleanly terminated")
    out = b"".join(parts)
    if len(out) != expected:
        fail(f"inflated chunk is {len(out)} bytes, expected {expected}")
    return out


def materialize(downloads: Path, g: dict, tmp: Path) -> None:
    with open(tmp, "wb") as fh:
        fh.truncate(g["object_size"])
        for r in g["ranges"]:
            data = (downloads / "ranges" / g["granule_id"] / f"{r['start']:012d}_{r['length']}.bin").read_bytes()
            if len(data) != r["length"] or hashlib.sha256(data).hexdigest() != r["sha256"]:
                fail(f"{g['granule_id']}: range {r['start']} fails size/SHA-256")
            fh.seek(r["start"])
            fh.write(data)


def walk(h5: h5lite.H5File) -> int:
    addr = h5.root_addr
    for name in P.VAR_PATH:
        links = h5.links(addr, index="creation_order")
        addr = links[name]
    return addr


def check_granule(raw, g: dict, sample: bytes) -> dict:
    h5 = h5lite.H5File(raw)
    root = h5.attributes(h5.root_addr)
    if root.get("processor_version") != P.PROCESSOR_ATTR or root.get("id") != g["granule_id"]:
        fail(f"{g['granule_id']}: processor/id attribute mismatch")
    var = walk(h5)
    attrs = h5.attributes(var)
    if attrs.get("_FillValue") != [0xFFFFFFFF]:
        fail(f"{g['granule_id']}: _FillValue mismatch")
    info = h5.dataset(var)
    _one, rows, cols = info["shape"]
    if (_one, cols) != (1, 450) or rows not in (4172, 4173):
        fail(f"{g['granule_id']}: shape {info['shape']}")
    if info["datatype"][:1] != b"\x10" or info["datatype"][4:8] != b"\x04\x00\x00\x00" or info["datatype"][1] & 0x09:
        fail(f"{g['granule_id']}: datatype is not little-endian unsigned 32-bit")
    if [f[0] for f in info["filters"]] != [2, 1] or info["filters"][0][2] != (4,):
        fail(f"{g['granule_id']}: filter pipeline {info['filters']}")
    cr, cc = info["chunk_dims"][1], info["chunk_dims"][2]
    if len(sample) != 4 * rows * cols:
        fail(f"{g['granule_id']}: sample size {len(sample)} != 4*{rows}*{cols}")
    entries, _ = h5.chunk_index(info["chunk_btree"], 4)
    seen = set()
    n = cr * cc
    for size, mask, off, addr in entries:
        if mask:
            fail("filter mask set")
        planes = inflate_stream(raw[addr:addr + size], 4 * n)
        r0, c0 = off[1], off[2]
        seen.add((r0, c0))
        width = min(cc, cols - c0)
        for r in range(min(cr, rows - r0)):
            start = 4 * ((r0 + r) * cols + c0)
            row = sample[start:start + 4 * width]
            for k in range(4):
                if row[k::4] != planes[k * n + r * cc:k * n + r * cc + width]:
                    fail(f"{g['granule_id']}: mismatch at chunk {(r0, c0)} row {r} byte plane {k}")
    want = {(r, c) for r in range(0, rows, cr) for c in range(0, cols, cc)}
    if seen != want or len(entries) != len(want):
        fail(f"{g['granule_id']}: chunk coverage {sorted(seen)} != {sorted(want)}")
    return {"rows": rows, "flag_values": attrs["flag_values"]}


def stats(sample: bytes, flag_values: list[int]) -> dict:
    words = array.array("I")
    if words.itemsize != 4:
        fail("array('I') is not 32-bit")
    words.frombytes(sample)
    if sys.byteorder != "little":
        words.byteswap()
    counts = collections.Counter(words)
    n = len(words)
    fill = counts.get(0xFFFFFFFF, 0)
    allowed = {v for v in flag_values if v < 256}
    modal, modal_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    valid = n - fill
    return {
        "value_count": n,
        "fill_count": fill,
        "distinct_words": len(counts),
        "modal_word": modal,
        "modal_fraction": modal_n / n,
        "upper16": sum(c for w, c in counts.items() if w != 0xFFFFFFFF and w >= 65536) / valid,
        "bad_low": sum(c for w, c in counts.items() if w != 0xFFFFFFFF and w % 256 not in allowed),
        "bit31": sum(c for w, c in counts.items() if w != 0xFFFFFFFF and w >= 0x80000000),
        "min": min(w for w in counts if w != 0xFFFFFFFF),
        "max_non_fill": max(w for w in counts if w != 0xFFFFFFFF),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    downloads, root = Path(args.downloads), Path(args.data_root)
    P.check_license(downloads)
    grans = P.granules(P.load_ranges())
    index_path = root / "index" / P.DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines()]
    if [r["granule_id"] for r in rows] != [g["granule_id"] for g in grans]:
        fail("index rows do not follow the pinned granule order")
    sample_dir = root / "samples" / P.DATASET_ID / P.SERIES_ID
    files = sorted(p.name for p in sample_dir.iterdir())
    if files != sorted(f"{g['granule_id']}.bin" for g in grans):
        fail("sample directory holds unexpected or missing files")
    tmp_dir = root / "filtered" / P.DATASET_ID / "verify_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    total_fill = 0
    for g, row in zip(grans, rows):
        rel = f"samples/{P.DATASET_ID}/{P.SERIES_ID}/{g['granule_id']}.bin"
        sample = (root / rel).read_bytes()
        tmp = tmp_dir / "granule.sparse"
        materialize(downloads, g, tmp)
        try:
            with open(tmp, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                info = check_granule(mm, g, sample)
        finally:
            tmp.unlink(missing_ok=True)
        st = stats(sample, info["flag_values"])
        if st["distinct_words"] < P.MIN_DISTINCT or st["modal_fraction"] > P.MAX_MODAL_SHARE \
                or st["fill_count"] / st["value_count"] > P.MAX_FILL_SHARE or st["upper16"] < P.MIN_UPPER16_SHARE \
                or st["bad_low"] or st["bit31"]:
            fail(f"{g['granule_id']}: degenerate or out-of-alphabet sample {st}")
        expect = {
            "dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID, "role": "primary", "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(sample), "value_count": st["value_count"],
            "sample_shape": [info["rows"], 450], "fill_count": st["fill_count"],
            "distinct_words": st["distinct_words"], "modal_word": st["modal_word"],
            "min": st["min"], "max_non_fill": st["max_non_fill"],
            "sha256": hashlib.sha256(sample).hexdigest(), "source_key": g["key"], "source_etag": g["etag"],
        }
        for key, value in expect.items():
            if row.get(key) != value:
                fail(f"{g['granule_id']}: index field {key}={row.get(key)!r}, expected {value!r}")
        if abs(row["modal_fraction"] - st["modal_fraction"]) > 1e-7:
            fail(f"{g['granule_id']}: modal_fraction mismatch")
        total_bytes += len(sample)
        total_fill += st["fill_count"]
        print(f"ok {g['granule_id']} rows={info['rows']} distinct={st['distinct_words']} "
              f"modal={st['modal_word']:#x}@{st['modal_fraction']:.3f} fill={st['fill_count']}")
    os.rmdir(tmp_dir)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == P.SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if (s["sample_count"], s["total_size_bytes"]) != (len(rows), total_bytes):
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    print(f"verify ok: {len(rows)} samples, {total_bytes} bytes, {total_fill} fill words kept in place")


if __name__ == "__main__":
    main()
