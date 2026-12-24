#!/usr/bin/env python3
"""Independent verification of the FeatureIds section-plane samples.

Deliberately does not import the build code or h5range.py:

* re-checks the sha256 of every local metadata piece against meta_ranges.tsv;
* parses the FeatureIds object header (v2 OHDR + OCHK continuation) at the
  pinned header address with its own minimal parser and checks the Dataspace
  (dims), Datatype (int32 LE signed), Data Layout (contiguous, pinned
  address/size) messages and the absence of any Filter Pipeline message;
* recomputes the plane plan (every 10th z) from those decoded dims/address,
  decodes every downloaded plane with struct (not array), re-applies the
  missing-value rule (skip planes with >= 80% zero voxels) and the ID domain
  [0, N-1], and derives the expected sample set;
* checks every sample is byte-identical to its downloaded plane, every index
  row's fields (size, count, min/max from stored int32, zero fraction,
  distinct count, sha256, byte range), rejects constant/degenerate samples,
  and checks manifest sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "nist_ambench2022_dream3d_ebsd_grain_feature_id_i32"
SERIES_ID = "feature_ids_i32"
# Independent pins: (FeatureIds object-header address, dims z,y,x,c, data address, CellFeatureData tuples)
PINS = {
    "in625": (4957277519, (510, 900, 900, 1), 7022778391, 324615),
    "in718": (3926082649, (525, 849, 734, 1), 5561894271, 620398),
}
FAILS: list[str] = []


def bad(msg: str) -> None:
    FAILS.append(msg)
    print(f"FAIL {msg}")


class Pieces:
    def __init__(self, folder: Path):
        self.segs = []
        for p in sorted(folder.glob("*.bin")):
            s, e = (int(v) for v in p.stem.split("-"))
            self.segs.append((s, e, p.read_bytes()))

    def read(self, addr: int, n: int) -> bytes:
        for s, e, blob in self.segs:
            if s <= addr and addr + n <= e:
                return blob[addr - s:addr - s + n]
        raise SystemExit(f"FATAL: metadata bytes {addr}+{n} not held locally")


def ohdr_messages(src: Pieces, addr: int) -> list[tuple[int, bytes]]:
    head = src.read(addr, 6)
    if head[:4] != b"OHDR" or head[4] != 2:
        raise SystemExit(f"FATAL: no v2 OHDR at {addr}")
    flags = head[5]
    pos = addr + 6 + (16 if flags & 0x20 else 0) + (4 if flags & 0x10 else 0)
    size_len = 1 << (flags & 3)
    chunk_len = int.from_bytes(src.read(pos, size_len), "little")
    pos += size_len
    hlen = 6 if flags & 0x04 else 4
    chunks = [(pos, pos + chunk_len)]
    out = []
    while chunks:
        start, end = chunks.pop(0)
        data = src.read(start, end - start)
        cur = 0
        while cur + hlen <= len(data):
            mtype = data[cur]
            msize = struct.unpack_from("<H", data, cur + 1)[0]
            payload = data[cur + hlen:cur + hlen + msize]
            if mtype == 0x10:
                caddr, clen = struct.unpack_from("<QQ", payload)
                if src.read(caddr, 4) != b"OCHK":
                    raise SystemExit(f"FATAL: no OCHK at {caddr}")
                chunks.append((caddr + 4, caddr + clen - 4))  # minus signature and checksum
            elif mtype:
                out.append((mtype, payload))
            cur += hlen + msize
    return out


def check_header(key: str, src: Pieces) -> tuple[tuple[int, ...], int]:
    hdr_addr, want_dims, want_addr, _ = PINS[key]
    msgs = ohdr_messages(src, hdr_addr)
    kinds = Counter(t for t, _ in msgs)
    if kinds[0x0B]:
        bad(f"{key}: FeatureIds carries a filter pipeline message")
    for t in (0x01, 0x03, 0x08):
        if kinds[t] != 1:
            bad(f"{key}: expected one message of type {t:#x}, found {kinds[t]}")
    space = next(p for t, p in msgs if t == 0x01)
    dtype = next(p for t, p in msgs if t == 0x03)
    layout = next(p for t, p in msgs if t == 0x08)
    if space[0] != 2:
        bad(f"{key}: dataspace version {space[0]}")
    rank = space[1]
    dims = struct.unpack_from(f"<{rank}Q", space, 4)
    if dims != want_dims:
        bad(f"{key}: dims {dims} != {want_dims}")
    klass, version = dtype[0] & 0x0F, dtype[0] >> 4
    size = struct.unpack_from("<I", dtype, 4)[0]
    offset, precision = struct.unpack_from("<HH", dtype, 8)
    if (klass, version, dtype[1] & 0x01, dtype[1] & 0x08, size, offset, precision) != (0, 1, 0, 0x08, 4, 0, 32):
        bad(f"{key}: datatype {dtype.hex()} is not little-endian signed 32-bit integer")
    if layout[0] != 3 or layout[1] != 1:
        bad(f"{key}: layout version/class {layout[0]}/{layout[1]} is not v3 contiguous")
    data_addr, storage = struct.unpack_from("<QQ", layout, 2)
    nz, ny, nx, nc = dims
    if data_addr != want_addr or storage != nz * ny * nx * nc * 4:
        bad(f"{key}: data extent {data_addr}+{storage} disagrees with pins/dims")
    print(f"header_ok {key} dims={dims} dtype=int32LE layout=contiguous addr={data_addr} storage={storage}")
    return dims, data_addr


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--meta-ranges", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID

    # 1. metadata pieces
    pinned = {}
    for line in Path(args.meta_ranges).read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, s, e, sha = line.split("\t")
            pinned[(key, int(s), int(e))] = sha
    for (key, s, e), sha in pinned.items():
        p = dl / "meta" / key / f"{s}-{e}.bin"
        if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != sha:
            bad(f"metadata piece {p} missing or sha256 mismatch")
    print(f"meta_pieces_ok {len(pinned)}")

    # 2. headers + expected sample set
    expected = []
    for key in PINS:
        dims, addr = check_header(key, Pieces(dl / "meta" / key))
        nz, ny, nx, _ = dims
        nbytes = ny * nx * 4
        for z in range(0, nz, 10):
            name = f"{key}_z{z:03d}.bin"
            blob = (dl / "planes" / name).read_bytes()
            if len(blob) != nbytes:
                bad(f"{name}: {len(blob)} bytes != {nbytes}")
                continue
            vals = struct.unpack(f"<{ny * nx}i", blob)
            zero = vals.count(0) / len(vals)
            lo, hi = min(vals), max(vals)
            if lo < 0 or hi >= PINS[key][3]:
                bad(f"{name}: FeatureIds outside [0, {PINS[key][3] - 1}] ({lo}..{hi})")
            if zero >= 0.80:
                print(f"skip_expected {name} zero_fraction={zero:.4f}")
                continue
            counts = Counter(vals)
            top_value, top_count = counts.most_common(1)[0]
            expected.append({"name": name, "key": key, "z": z, "blob": blob, "lo": lo, "hi": hi,
                             "zero": zero, "distinct": len(counts), "top": (top_value, top_count / len(vals)),
                             "range": [addr + z * nbytes, addr + (z + 1) * nbytes - 1]})

    # 3. index + samples
    rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    if [r["sample_path"] for r in rows] != [f"samples/{DATASET_ID}/{SERIES_ID}/{e['name']}" for e in expected]:
        bad("index rows do not match the expected kept-plane set/order")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(e["name"] for e in expected):
        bad("sample directory holds unexpected files")
    total = 0
    for row, e in zip(rows, expected):
        sample = (root / row["sample_path"]).read_bytes()
        total += len(sample)
        if sample != e["blob"]:
            bad(f"{e['name']}: sample is not byte-identical to the downloaded FeatureIds plane")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(sample),
            "value_count": len(sample) // 4, "min": e["lo"], "max": e["hi"], "distinct_values": e["distinct"],
            "zero_fraction": round(e["zero"], 6), "sha256": hashlib.sha256(sample).hexdigest(),
            "source_byte_range": e["range"], "z_index": e["z"], "volume": e["key"],
        }
        for k, v in checks.items():
            if row.get(k) != v:
                bad(f"{e['name']}: index {k}={row.get(k)!r} != {v!r}")
        if e["distinct"] < 100:
            bad(f"{e['name']}: only {e['distinct']} distinct FeatureIds (degenerate)")
        if e["top"][1] >= 0.80:
            bad(f"{e['name']}: value {e['top'][0]} covers {e['top'][1]:.1%} of the plane")
        print(f"sample_ok {e['name']} zero={e['zero']:.4f} distinct={e['distinct']} max={e['hi']} "
              f"top={e['top'][0]}:{e['top'][1]:.3f}")
    if len(expected) < 20:
        bad(f"only {len(expected)} kept planes")

    # 4. manifest
    man = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(man["series"]) != 1:
        bad("manifest must declare exactly one series feature_ids_i32")
    else:
        s = series[0]
        if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
            bad(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                f"!= realized {len(rows)}/{total}")
    if FAILS:
        print(f"verify FAILED ({len(FAILS)} problems)")
        sys.exit(1)
    print(f"verify=ok samples={len(rows)} total_bytes={total} "
          f"per_volume={dict(Counter(e['key'] for e in expected))}")


if __name__ == "__main__":
    main()
