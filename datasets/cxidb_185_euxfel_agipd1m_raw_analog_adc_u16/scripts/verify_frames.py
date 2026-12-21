#!/usr/bin/env python3
"""Independent verifier for cxidb_185_euxfel_agipd1m_raw_analog_adc_u16.

It does not reuse the build path (agipd185.py / h5lite).  It re-reads
scripts/pins.tsv with its own parser and re-derives every frame location
directly from the fetched B-tree leaf bytes:

* each pinned meta range must match its SHA-256;
* for each file, some fetched meta range must contain a v1 B-tree leaf
  (``TREE``, type 1, level 0) holding the key (32*chunk, 0, 0, 0, 0) with stored
  size 8,388,608 and filter mask 0; its child pointer is the data chunk
  address, and every pinned frame offset must equal address + k*262,144;
* likewise leaves keyed (32*chunk, 0, 0) with sizes 64 / 256 / 256 must point
  at fetched cellId / trainId / pulseId chunks whose k-th values equal the
  pins and the index rows;
* each sample must be byte-identical to its fetched analog-plane range and
  pass the same frame rules as build (<=16383, >=256 distinct values, modal
  fraction <=0.5, mean 1000..12000), with no duplicate frame and no repeated
  (module, train, cell);
* the index must have exactly the contract fields, the scope must be 9 runs x
  16 modules x 8 frames, and the manifest's sample_count / total_size_bytes
  must equal the realized output.
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "cxidb_185_euxfel_agipd1m_raw_analog_adc_u16"
SERIES_ID = "agipd_analog_adc_u16"
HERE = Path(__file__).resolve().parent
RUNS = ["r0079", "r0080", "r0084", "r0085", "r0095", "r0096", "r0097", "r0098", "r0099"]
FRAME = 262144
ANALOG = 131072


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def read_pins() -> dict:
    lines = (HERE / "pins.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    files: dict = {}
    for line in lines[1:]:
        if not line:
            continue
        r = dict(zip(head, line.split("\t")))
        f = files.setdefault(r["file"], {"size": int(r["content_length"]), "meta": [], "frames": []})
        (f["meta"] if r["kind"] == "meta" else f["frames"]).append(r)
    return files


def leaf_child(blobs: list[tuple[int, bytes]], key: tuple[int, ...], size: int) -> int:
    """The unique child address of a type-1 level-0 TREE entry with ``key`` and stored ``size``."""
    hits = leaf_children(blobs, key, size)
    if len(hits) != 1:
        fail(f"leaf entry for key {key} size {size}: found {sorted(hits)}")
    return hits.pop()


def leaf_children(blobs: list[tuple[int, bytes]], key: tuple[int, ...], size: int) -> set[int]:
    rank = len(key)
    ksz = 8 + 8 * rank
    hits = set()
    for _start, blob in blobs:
        pos = blob.find(b"TREE")
        while pos >= 0:
            if pos + 24 <= len(blob) and blob[pos + 4] == 1 and blob[pos + 5] == 0:
                used = struct.unpack_from("<H", blob, pos + 6)[0]
                p = pos + 24
                for _ in range(used):
                    if p + ksz + 8 > len(blob):
                        break
                    s, mask = struct.unpack_from("<II", blob, p)
                    if struct.unpack_from(f"<{rank}Q", blob, p + 8) == key and s == size and mask == 0:
                        hits.add(struct.unpack_from("<Q", blob, p + ksz)[0])
                    p += ksz + 8
            pos = blob.find(b"TREE", pos + 4)
    return hits


def try_read(blobs: list[tuple[int, bytes]], addr: int, n: int) -> bytes | None:
    for start, blob in blobs:
        if start <= addr and addr + n <= start + len(blob):
            return blob[addr - start:addr - start + n]
    return None


def read_abs(blobs: list[tuple[int, bytes]], addr: int, n: int) -> bytes:
    for start, blob in blobs:
        if start <= addr and addr + n <= start + len(blob):
            return blob[addr - start:addr - start + n]
    fail(f"bytes {addr}+{n} not inside any fetched meta range")


def check_frame(vals: tuple) -> str | None:
    if max(vals) > 16383:
        return "above 14-bit range"
    c = Counter(vals)
    if len(c) < 256:
        return "fewer than 256 distinct values"
    if c.most_common(1)[0][1] * 2 > len(vals):
        return "dominant value"
    mean = sum(vals) / len(vals)
    if not 1000 <= mean <= 12000:
        return f"mean {mean}"
    return None


def main() -> int:
    data_root = Path(sys.argv[1])
    recipe = HERE.parent
    ddir = data_root / "downloads" / DATASET_ID
    pins = read_pins()
    if len(pins) != 144:
        fail(f"{len(pins)} pinned files")
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")
    required = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"}
    hashes: set[str] = set()
    keys: set[tuple] = set()
    scope = Counter()
    n_checked = 0
    for name, f in sorted(pins.items()):
        stem = name[:-3]
        run, module = "r" + name[5:9], int(name[15:17])
        scope[(run, module)] += 1
        blobs = []
        for m in f["meta"]:
            off, ln = int(m["offset"]), int(m["length"])
            data = (ddir / stem / f"meta_{off}_{ln}.bin").read_bytes()
            if len(data) != ln or hashlib.sha256(data).hexdigest() != m["sha256"]:
                fail(f"{name} meta @{off} length/sha256")
            blobs.append((off, data))
        if blobs[0][0] != 0 or blobs[0][1][:8] != b"\x89HDF\r\n\x1a\n":
            fail(f"{name}: first meta range is not the HDF5 superblock")
        if struct.unpack_from("<Q", blobs[0][1], 28)[0] != f["size"]:
            fail(f"{name}: superblock EOF != pinned content length")
        chunks = {int(fr["chunk"]) for fr in f["frames"]}
        if len(chunks) != 1 or len(f["frames"]) != 8:
            fail(f"{name}: frame pins")
        chunk = chunks.pop()
        data_addr = leaf_child(blobs, (32 * chunk, 0, 0, 0, 0), 32 * FRAME)
        # Side chunks keyed (32*chunk, 0, 0): cellId (32 x u16 = 64 B), trainId and pulseId (32 x u64 = 256 B).
        # Other per-frame datasets (status u16, length u32) may also have a leaf inside a fetched range, so each
        # candidate chunk that was fetched is classified by content and every role must be filled exactly once.
        side = {}
        for addr in leaf_children(blobs, (32 * chunk, 0, 0), 64):
            raw = try_read(blobs, addr, 64)
            if raw is None:
                continue
            vals = struct.unpack("<32H", raw)
            if max(vals) < 352 and len(set(vals)) > 1:
                if "cell_id" in side:
                    fail(f"{name}: ambiguous cellId chunk")
                side["cell_id"] = vals
        for addr in leaf_children(blobs, (32 * chunk, 0, 0), 256):
            raw = try_read(blobs, addr, 256)
            if raw is None:
                continue
            vals = struct.unpack("<32Q", raw)
            role = "train_id" if len(set(vals)) <= 2 and min(vals) > 10**8 else "pulse_id" if len(set(vals)) > 2 and max(vals) < 4096 else None
            if role:
                if role in side:
                    fail(f"{name}: ambiguous {role} chunk")
                side[role] = vals
        if set(side) != {"cell_id", "train_id", "pulse_id"}:
            fail(f"{name}: side chunks found for {sorted(side)} only")
        for fr in f["frames"]:
            k = int(fr["k"])
            off = int(fr["offset"])
            if off != data_addr + k * FRAME:
                fail(f"{name} frame {k}: offset {off} != chunk {data_addr} + k*{FRAME}")
            if int(fr["frame_index"]) != 32 * chunk + k:
                fail(f"{name} frame {k}: frame_index")
            for label in ("cell_id", "train_id", "pulse_id"):
                if side[label][k] != int(fr[label]):
                    fail(f"{name} frame {k}: {label} {side[label][k]} != pin {fr[label]}")
            raw = (ddir / stem / f"frame_{off}_{ANALOG}.bin").read_bytes()
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}_f{int(fr['frame_index']):06d}.bin"
            sample = (data_root / rel).read_bytes()
            if sample != raw:
                fail(f"{rel}: sample differs from fetched analog plane")
            vals = struct.unpack("<65536H", sample)
            problem = check_frame(vals)
            if problem:
                fail(f"{rel}: {problem}")
            h = hashlib.sha256(sample).hexdigest()
            if h in hashes:
                fail(f"{rel}: duplicate frame")
            hashes.add(h)
            key = (module, side["train_id"][k], side["cell_id"][k])
            if key in keys:
                fail(f"{rel}: repeated (module, train, cell)")
            keys.add(key)
            row = by_path.get(rel)
            if row is None:
                fail(f"{rel}: missing from index")
            if not required <= row.keys():
                fail(f"{rel}: index row lacks {required - row.keys()}")
            expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                      "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": ANALOG,
                      "value_count": 65536, "min": min(vals), "max": max(vals), "sha256": h,
                      "cell_id": side["cell_id"][k], "train_id": side["train_id"][k],
                      "pulse_id": side["pulse_id"][k], "module": module, "run": run, "source_offset": off}
            for kk, vv in expect.items():
                if row.get(kk) != vv:
                    fail(f"{rel}: index {kk}={row.get(kk)!r} expected {vv!r}")
            n_checked += 1
    if n_checked != len(rows) or n_checked != 1152:
        fail(f"checked {n_checked} samples, index has {len(rows)}, expected 1152")
    if set(scope) != {(r, m) for r in RUNS for m in range(16)} or set(scope.values()) != {1}:
        fail("scope is not exactly one file per (run, module)")
    sdir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.glob("*.bin"))
    if len(on_disk) != n_checked:
        fail(f"{len(on_disk)} sample files on disk, {n_checked} indexed")
    if len({r["cell_id"] for r in rows}) < 300:
        fail("fewer than 300 distinct storage cells")
    man = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    total = sum(r["sample_size_bytes"] for r in rows)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    print(json.dumps({"verified_samples": n_checked, "bytes": total, "distinct_cells": len({r['cell_id'] for r in rows}),
                      "global_min": min(r["min"] for r in rows), "global_max": max(r["max"] for r in rows)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
