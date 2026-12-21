#!/usr/bin/env python3
"""Assemble OpenOrganelle COSEM N5 em/fibsem-uint16/s4 volumes into raw
little-endian uint16 z/y/x samples (one sample per volume).

N5 default-mode block layout: big-endian u16 mode (0), u16 ndim (3),
ndim x big-endian u32 block dims in dataset order (x, y, z; edge blocks are
truncated to the dataset bounds), then one gzip (RFC1952) stream of
big-endian uint16 voxels with x fastest, then y, then z. An absent block is
all zero by N5 convention (none are absent in the pinned listings).

Subcommands: ``selftest`` (synthetic volume with truncated edge blocks and an
absent block, plus malformed-block rejections) and ``build``.
"""
from __future__ import annotations

import argparse
import array
import collections
import gzip
import hashlib
import json
import os
import struct
import sys
import tempfile
from pathlib import Path

DATASET_ID = "openorganelle_cosem_fibsem_raw_volume_s4_u16"
SERIES_ID = "cosem_fibsem_raw_intensity_s4_u16"

# Regime rules shared with verify (documented in manifest/README).
MAX_ZERO_SHARE = 0.70
MAX_MODE_SHARE = 0.80
NONZERO_MEDIAN_RANGE = (15000, 32000)
MIN_DISTINCT = 4000


class BlockError(Exception):
    pass


def read_volumes(path: Path) -> list[dict]:
    vols = []
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        ds, dims, block, nobj, nbytes, sha = line.split("\t")
        vols.append({"dataset": ds, "dims": [int(v) for v in dims.split("x")],
                     "block": [int(v) for v in block.split("x")], "objects": int(nobj)})
    return vols


def decode_block(data: bytes, valid_dims: list[int], block: list[int]) -> tuple[bytes, list[int]]:
    """Return (little-endian uint16 voxel bytes with x fastest, stored dims).

    The stored block dims must equal either the in-bounds (edge-truncated)
    dims, as the N5 spec writes them, or the full blockSize; the janelia-cosem
    s4 writers store edge blocks at full blockSize with zero padding beyond
    the dataset bounds (checked by assemble()).
    """
    if len(data) < 4:
        raise BlockError("short header")
    mode, ndim = struct.unpack(">HH", data[:4])
    if mode != 0:
        raise BlockError(f"unsupported N5 block mode {mode}")
    if ndim != 3:
        raise BlockError(f"ndim {ndim} != 3")
    hdr = 4 + 4 * ndim
    if len(data) < hdr:
        raise BlockError("short header")
    dims = list(struct.unpack(">3I", data[4:hdr]))
    if dims != list(valid_dims) and dims != list(block):
        raise BlockError(f"block dims {dims} are neither in-bounds {valid_dims} nor blockSize {block}")
    if data[hdr:hdr + 2] != b"\x1f\x8b":
        raise BlockError("payload is not gzip (RFC1952)")
    raw = gzip.decompress(data[hdr:])
    if len(raw) != 2 * dims[0] * dims[1] * dims[2]:
        raise BlockError(f"payload {len(raw)} bytes != 2*prod({dims})")
    a = array.array("H")
    a.frombytes(raw)
    if sys.byteorder == "little":
        a.byteswap()  # big-endian source -> native little-endian
    return a.tobytes(), dims


def assemble(dims: list[int], block: list[int], load, stats: dict | None = None) -> bytearray:
    """dims/block in N5 order (x, y, z). load(ix, iy, iz) -> bytes or None.

    Output is C order (z, y, x), x fastest, little-endian uint16. Voxels of
    full-size edge blocks beyond the dataset bounds are dropped and must be 0.
    """
    X, Y, Z = dims
    out = bytearray(2 * X * Y * Z)
    grid = [(d + b - 1) // b for d, b in zip(dims, block)]
    for iz in range(grid[2]):
        for iy in range(grid[1]):
            for ix in range(grid[0]):
                vdims = [min(b, d - i * b) for i, d, b in zip((ix, iy, iz), dims, block)]
                data = load(ix, iy, iz)
                if data is None:
                    continue  # absent block: zeros (already zero-filled)
                le, sdims = decode_block(data, vdims, block)
                bx, by, bz = vdims
                sx, sy = sdims[0], sdims[1]
                x0, y0, z0 = ix * block[0], iy * block[1], iz * block[2]
                row = 2 * bx
                padded = sdims != vdims
                scratch = bytearray(le) if padded else None
                zero_row = bytes(row)
                for z in range(bz):
                    for y in range(by):
                        src = ((z * sy) + y) * sx * 2
                        dst = (((z0 + z) * Y + (y0 + y)) * X + x0) * 2
                        out[dst:dst + row] = le[src:src + row]
                        if padded:
                            scratch[src:src + row] = zero_row
                if padded:
                    if scratch.count(0) != len(scratch):
                        raise BlockError(f"block {ix}/{iy}/{iz}: nonzero voxels beyond the dataset bounds "
                                         f"(stored {sdims}, in-bounds {vdims})")
                    if stats is not None:
                        stats["padded_edge_blocks"] = stats.get("padded_edge_blocks", 0) + 1
                elif stats is not None and sdims != list(block):
                    stats["truncated_edge_blocks"] = stats.get("truncated_edge_blocks", 0) + 1
    return out


def volume_stats(buf: bytes | bytearray) -> dict:
    a = array.array("H")
    a.frombytes(bytes(buf))
    if sys.byteorder != "little":
        a.byteswap()
    hist = collections.Counter(a)
    n = len(a)
    zeros = hist.get(0, 0)
    nonzero = n - zeros
    med = None
    if nonzero:
        half = (nonzero - 1) // 2
        acc = 0
        for value in sorted(k for k in hist if k):
            acc += hist[value]
            if acc > half:
                med = value
                break
    mode_value, mode_count = hist.most_common(1)[0]
    return {"value_count": n, "min": min(hist), "max": max(hist), "zero_count": zeros,
            "zero_share": zeros / n, "nonzero_median": med, "distinct_values": len(hist),
            "mode_value": mode_value, "mode_share": mode_count / n}


def check_regime(name: str, st: dict) -> None:
    errs = []
    if st["distinct_values"] < 2:
        errs.append("constant volume")
    if st["zero_share"] > MAX_ZERO_SHARE:
        errs.append(f"zero share {st['zero_share']:.3f} > {MAX_ZERO_SHARE}")
    if st["mode_share"] >= MAX_MODE_SHARE:
        errs.append(f"modal value share {st['mode_share']:.3f} >= {MAX_MODE_SHARE}")
    lo, hi = NONZERO_MEDIAN_RANGE
    if st["nonzero_median"] is None or not lo <= st["nonzero_median"] <= hi:
        errs.append(f"nonzero median {st['nonzero_median']} outside [{lo}, {hi}] intensity band")
    if st["distinct_values"] < MIN_DISTINCT:
        errs.append(f"only {st['distinct_values']} distinct values (< {MIN_DISTINCT})")
    if errs:
        raise SystemExit(f"ERROR: {name}: " + "; ".join(errs))


# ---------------------------------------------------------------- self-test
def _make_block(vals_le_order: list[int], bdims: list[int], mode: int = 0, ndim: int = 3,
                zlib_instead: bool = False) -> bytes:
    import zlib
    payload = struct.pack(f">{len(vals_le_order)}H", *vals_le_order)
    comp = zlib.compress(payload) if zlib_instead else gzip.compress(payload)
    return struct.pack(">HH", mode, ndim) + struct.pack(f">{len(bdims)}I", *bdims) + comp


def selftest() -> None:
    dims = [7, 5, 6]     # x, y, z
    block = [4, 3, 4]    # truncated edges on every axis: grid 2 x 2 x 2
    def truth(x, y, z):
        return (1000 * z + 37 * y + x * 3 + 60000 * ((x + y + z) % 2)) % 65536
    absent = (1, 0, 1)
    X, Y, Z = dims

    def make_blocks(padded: bool, pad_value: int = 0) -> dict:
        blocks = {}
        for iz in range(2):
            for iy in range(2):
                for ix in range(2):
                    vd = [min(b, d - i * b) for i, d, b in zip((ix, iy, iz), dims, block)]
                    sd = list(block) if padded else vd
                    vals = []
                    for z in range(sd[2]):
                        for y in range(sd[1]):
                            for x in range(sd[0]):
                                inside = x < vd[0] and y < vd[1] and z < vd[2]
                                vals.append(truth(ix * 4 + x, iy * 3 + y, iz * 4 + z) if inside else pad_value)
                    blocks[(ix, iy, iz)] = _make_block(vals, sd)
        return blocks

    for padded in (False, True):
        blocks = make_blocks(padded)
        st: dict = {}
        out = assemble(dims, block, lambda ix, iy, iz: None if (ix, iy, iz) == absent else blocks[(ix, iy, iz)], st)
        got = struct.unpack(f"<{X * Y * Z}H", bytes(out))
        for z in range(Z):
            for y in range(Y):
                for x in range(X):
                    in_absent = (x // 4, y // 3, z // 4) == absent
                    want = 0 if in_absent else truth(x, y, z)
                    if got[(z * Y + y) * X + x] != want:
                        raise SystemExit(f"selftest FAIL (padded={padded}) at x={x} y={y} z={z}: "
                                         f"{got[(z * Y + y) * X + x]} != {want}")
        key = "padded_edge_blocks" if padded else "truncated_edge_blocks"
        if st.get(key) != 6:  # 7 present blocks, 1 interior (0,0,0)
            raise SystemExit(f"selftest FAIL: {key}={st.get(key)} expected 6")
    # Nonzero voxels beyond the bounds of a full-size edge block are rejected.
    blocks = make_blocks(True, pad_value=7)
    try:
        assemble(dims, block, lambda ix, iy, iz: blocks[(ix, iy, iz)])
    except BlockError:
        pass
    else:
        raise SystemExit("selftest FAIL: nonzero edge padding accepted")
    # Malformed blocks must be rejected.
    good_dims, full = [3, 2, 2], [4, 4, 4]
    vals = list(range(12))
    bad = {
        "varlength mode": _make_block(vals, good_dims, mode=1),
        "ndim 2": _make_block(vals, good_dims, ndim=2)[:4] + struct.pack(">2I", 3, 2) + gzip.compress(b"\0" * 24),
        "zlib not gzip": _make_block(vals, good_dims, zlib_instead=True),
        "wrong dims": _make_block(vals, [2, 3, 2]),
        "short payload": _make_block(vals[:10], good_dims),
        "short header": b"\x00\x00\x00\x03\x00",
    }
    for label, blob in bad.items():
        try:
            decode_block(blob, good_dims, full)
        except (BlockError, OSError, EOFError, struct.error):
            continue
        raise SystemExit(f"selftest FAIL: malformed block accepted ({label})")
    st = volume_stats(struct.pack("<6H", 0, 0, 5, 7, 7, 9))
    assert st["zero_count"] == 2 and st["nonzero_median"] == 7 and st["max"] == 9 and st["min"] == 0, st
    print("selftest_ok synthetic N5 assembly (edge blocks truncated and full-size zero-padded on x/y/z, "
          "absent block, nonzero padding and 6 malformed blocks rejected)")


# -------------------------------------------------------------------- build
def build(args) -> None:
    vols = read_volumes(args.volumes)
    samples_dir = args.samples_dir / SERIES_ID
    samples_dir.mkdir(parents=True, exist_ok=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    expected_names = set()
    rows, stats_out, digests = [], [], {}
    for v in vols:
        ds = v["dataset"]
        base = args.download_dir / ds / "s4"
        counts = {"present": 0, "absent": 0}

        def load(ix, iy, iz, base=base, counts=counts):
            p = base / str(ix) / str(iy) / str(iz)
            if not p.exists():
                counts["absent"] += 1
                return None
            counts["present"] += 1
            return p.read_bytes()

        edge: dict = {}
        try:
            buf = assemble(v["dims"], v["block"], load, edge)
        except BlockError as e:
            raise SystemExit(f"ERROR: {ds}: {e}")
        X, Y, Z = v["dims"]
        if len(buf) != 2 * X * Y * Z:
            raise SystemExit(f"ERROR: {ds}: {len(buf)} bytes != 2*{X}*{Y}*{Z}")
        if counts["absent"] or counts["present"] != v["objects"]:
            raise SystemExit(f"ERROR: {ds}: present={counts['present']} absent={counts['absent']}, pinned {v['objects']} blocks")
        st = volume_stats(buf)
        check_regime(ds, st)
        sha = hashlib.sha256(buf).hexdigest()
        if sha in digests:
            raise SystemExit(f"ERROR: {ds} duplicates {digests[sha]}")
        digests[sha] = ds
        name = f"{ds}__s4_z{Z}_y{Y}_x{X}.u16"
        expected_names.add(name)
        out = samples_dir / name
        tmp = out.with_suffix(".u16.part")
        tmp.write_bytes(buf)
        os.replace(tmp, out)
        rel = out.relative_to(args.data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(buf), "value_count": X * Y * Z,
            "shape": [Z, Y, X], "axes": ["z", "y", "x"], "source_dataset": ds,
            "source_array": f"{ds}/{ds}.n5/em/fibsem-uint16/s4", "blocks": v["objects"],
            "min": st["min"], "max": st["max"], "zero_share": round(st["zero_share"], 6),
            "nonzero_median": st["nonzero_median"], "distinct_values": st["distinct_values"],
            "padded_edge_blocks": edge.get("padded_edge_blocks", 0),
            "truncated_edge_blocks": edge.get("truncated_edge_blocks", 0),
            "sha256": sha,
        }
        rows.append(row)
        stats_out.append({**row, "mode_value": st["mode_value"], "mode_share": st["mode_share"]})
        print(f"sample {name} bytes={len(buf)} min={st['min']} max={st['max']} zero_share={st['zero_share']:.4f} "
              f"nonzero_median={st['nonzero_median']} distinct={st['distinct_values']} mode={st['mode_value']}@{st['mode_share']:.4f}")
    for stale in samples_dir.iterdir():
        if stale.name not in expected_names:
            stale.unlink()
            print(f"removed stale file {stale.name}")
    tmp = args.index.with_suffix(".jsonl.part")
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    os.replace(tmp, args.index)
    args.stats.write_text(json.dumps(stats_out, indent=1, sort_keys=True) + "\n")
    print(f"build_ok samples={len(rows)} values={sum(r['value_count'] for r in rows)} "
          f"bytes={sum(r['sample_size_bytes'] for r in rows)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "build"])
    ap.add_argument("--volumes", type=Path)
    ap.add_argument("--download-dir", type=Path)
    ap.add_argument("--samples-dir", type=Path)
    ap.add_argument("--index", type=Path)
    ap.add_argument("--stats", type=Path)
    ap.add_argument("--data-root", type=Path)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    else:
        build(args)


if __name__ == "__main__":
    main()
