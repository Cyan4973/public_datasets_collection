#!/usr/bin/env python3
"""Assemble OpenOrganelle COSEM N5 labels/er_pred/s4 volumes into raw uint8
z/y/x samples (one sample per volume).

N5 default-mode block layout: big-endian u16 mode (0), u16 ndim (3),
ndim x big-endian u32 block dims in dataset order (x, y, z), then one gzip
(RFC1952) stream of uint8 voxels with x fastest, then y, then z. Edge blocks
may be stored truncated to the dataset bounds (N5 spec) or at full blockSize
with zero padding (what the janelia-cosem writers produced); both are
accepted, the padding must be zero and is dropped. A block that is absent
from the S3 listing is N5 fill (0); absent blocks are expected in jrc_cos7-11
and jrc_hela-bfa, and their number per volume is pinned in volumes.tsv.

Subcommands: ``selftest`` (synthetic volume with truncated and padded edge
blocks and an absent block, plus malformed-block rejections) and ``build``.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import os
import struct
from pathlib import Path

DATASET_ID = "openorganelle_cosem_er_cnn_prediction_volume_s4_u8"
SERIES_ID = "cosem_er_pred_s4_u8"
ARRAY = "labels/er_pred/s4"

# Degeneracy rules shared with verify (documented in manifest/README). The
# ER prediction is sparse by nature (0 = farther from ER than the network's
# saturated distance range), so the zero share is recorded, not capped at
# 0.80; a volume must still carry a real ER signal.
MIN_NONZERO_SHARE = 0.02
MIN_DISTINCT = 100
MIN_MAX = 128
MIN_ABOVE_127_VOXELS = 1000


class BlockError(Exception):
    pass


def read_volumes(path: Path) -> list[dict]:
    vols = []
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        ds, dims, block, ngrid, nobj, _nbytes, _sha = line.split("\t")
        vols.append({"dataset": ds, "dims": [int(v) for v in dims.split("x")],
                     "block": [int(v) for v in block.split("x")],
                     "grid_blocks": int(ngrid), "objects": int(nobj)})
    return vols


def decode_block(data: bytes, valid_dims: list[int], block: list[int]) -> tuple[bytes, list[int]]:
    """Return (uint8 voxel bytes with x fastest, stored dims)."""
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
    if len(raw) != dims[0] * dims[1] * dims[2]:
        raise BlockError(f"payload {len(raw)} bytes != prod({dims})")
    return raw, dims


def assemble(dims: list[int], block: list[int], load, stats: dict | None = None) -> bytearray:
    """dims/block in N5 order (x, y, z). load(ix, iy, iz) -> bytes or None.

    Output is C order (z, y, x), x fastest, uint8. Voxels of full-size edge
    blocks beyond the dataset bounds are dropped and must be 0.
    """
    X, Y, Z = dims
    out = bytearray(X * Y * Z)
    grid = [(d + b - 1) // b for d, b in zip(dims, block)]
    st = stats if stats is not None else {}
    for key in ("present_blocks", "absent_blocks", "absent_voxels", "padded_edge_blocks", "truncated_edge_blocks"):
        st.setdefault(key, 0)
    for iz in range(grid[2]):
        for iy in range(grid[1]):
            for ix in range(grid[0]):
                vdims = [min(b, d - i * b) for i, d, b in zip((ix, iy, iz), dims, block)]
                data = load(ix, iy, iz)
                if data is None:
                    st["absent_blocks"] += 1
                    st["absent_voxels"] += vdims[0] * vdims[1] * vdims[2]
                    continue  # N5 fill value 0 (already zero-filled)
                st["present_blocks"] += 1
                raw, sdims = decode_block(data, vdims, block)
                bx, by, bz = vdims
                sx, sy = sdims[0], sdims[1]
                x0, y0, z0 = ix * block[0], iy * block[1], iz * block[2]
                padded = sdims != vdims
                scratch = bytearray(raw) if padded else None
                zero_row = bytes(bx)
                for z in range(bz):
                    for y in range(by):
                        src = (z * sy + y) * sx
                        dst = ((z0 + z) * Y + (y0 + y)) * X + x0
                        out[dst:dst + bx] = raw[src:src + bx]
                        if padded:
                            scratch[src:src + bx] = zero_row
                if padded:
                    if scratch.count(0) != len(scratch):
                        raise BlockError(f"block {ix}/{iy}/{iz}: nonzero voxels beyond the dataset bounds "
                                         f"(stored {sdims}, in-bounds {vdims})")
                    st["padded_edge_blocks"] += 1
                elif sdims != list(block):
                    st["truncated_edge_blocks"] += 1
    return out


def volume_stats(buf: bytes | bytearray) -> dict:
    hist = collections.Counter(bytes(buf))
    n = len(buf)
    zeros = hist.get(0, 0)
    half, acc, med = (n - 1) // 2, 0, None
    for value in sorted(hist):
        acc += hist[value]
        if acc > half:
            med = value
            break
    mode_value, mode_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    return {"value_count": n, "min": min(hist), "max": max(hist), "median": med,
            "zero_count": zeros, "zero_share": zeros / n, "distinct_values": len(hist),
            "mode_value": mode_value, "mode_share": mode_count / n,
            "above_127_voxels": sum(c for v, c in hist.items() if v > 127)}


def check_regime(name: str, st: dict) -> None:
    errs = []
    if st["distinct_values"] < 2:
        errs.append("constant volume")
    if 1 - st["zero_share"] < MIN_NONZERO_SHARE:
        errs.append(f"nonzero share {1 - st['zero_share']:.4f} < {MIN_NONZERO_SHARE}")
    if st["distinct_values"] < MIN_DISTINCT:
        errs.append(f"only {st['distinct_values']} distinct values (< {MIN_DISTINCT})")
    if st["max"] < MIN_MAX:
        errs.append(f"max {st['max']} < {MIN_MAX} (no ER plateau)")
    if st["above_127_voxels"] < MIN_ABOVE_127_VOXELS:
        errs.append(f"only {st['above_127_voxels']} voxels > 127")
    if errs:
        raise SystemExit(f"ERROR: {name}: " + "; ".join(errs))


# ---------------------------------------------------------------- self-test
def _make_block(vals: list[int], bdims: list[int], mode: int = 0, ndim: int = 3,
                zlib_instead: bool = False) -> bytes:
    import zlib
    payload = bytes(vals)
    comp = zlib.compress(payload) if zlib_instead else gzip.compress(payload)
    return struct.pack(">HH", mode, ndim) + struct.pack(f">{len(bdims)}I", *bdims) + comp


def selftest() -> None:
    dims = [7, 5, 6]     # x, y, z
    block = [4, 3, 4]    # edges on every axis: grid 2 x 2 x 2
    def truth(x, y, z):
        return (100 * z + 37 * y + x * 3 + 1) % 256 or 1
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
        for z in range(Z):
            for y in range(Y):
                for x in range(X):
                    in_absent = (x // 4, y // 3, z // 4) == absent
                    want = 0 if in_absent else truth(x, y, z)
                    if out[(z * Y + y) * X + x] != want:
                        raise SystemExit(f"selftest FAIL (padded={padded}) at x={x} y={y} z={z}: "
                                         f"{out[(z * Y + y) * X + x]} != {want}")
        key = "padded_edge_blocks" if padded else "truncated_edge_blocks"
        if st.get(key) != 6 or st["absent_blocks"] != 1 or st["present_blocks"] != 7 \
                or st["absent_voxels"] != 3 * 3 * 2:
            raise SystemExit(f"selftest FAIL: stats {st}")
    blocks = make_blocks(True, pad_value=7)
    try:
        assemble(dims, block, lambda ix, iy, iz: blocks[(ix, iy, iz)])
    except BlockError:
        pass
    else:
        raise SystemExit("selftest FAIL: nonzero edge padding accepted")
    good_dims, full = [3, 2, 2], [4, 4, 4]
    vals = list(range(12))
    bad = {
        "varlength mode": _make_block(vals, good_dims, mode=1),
        "ndim 2": _make_block(vals, good_dims, ndim=2)[:4] + struct.pack(">2I", 3, 2) + gzip.compress(b"\0" * 6),
        "zlib not gzip": _make_block(vals, good_dims, zlib_instead=True),
        "wrong dims": _make_block(vals, [2, 3, 2]),
        "short payload": _make_block(vals[:10], good_dims),
        "uint16-sized payload": _make_block(vals * 2, good_dims),
        "short header": b"\x00\x00\x00\x03\x00",
    }
    for label, blob in bad.items():
        try:
            decode_block(blob, good_dims, full)
        except (BlockError, OSError, EOFError, struct.error):
            continue
        raise SystemExit(f"selftest FAIL: malformed block accepted ({label})")
    st = volume_stats(bytes([0, 0, 0, 5, 7, 200]))
    assert st["zero_count"] == 3 and st["median"] == 0 and st["max"] == 200 and st["above_127_voxels"] == 1, st
    print("selftest_ok synthetic uint8 N5 assembly (edge blocks truncated and full-size zero-padded on x/y/z, "
          "absent block as fill 0, nonzero padding and 7 malformed blocks rejected)")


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

        def load(ix, iy, iz, base=base):
            p = base / str(ix) / str(iy) / str(iz)
            return p.read_bytes() if p.exists() else None

        bst: dict = {}
        try:
            buf = assemble(v["dims"], v["block"], load, bst)
        except BlockError as e:
            raise SystemExit(f"ERROR: {ds}: {e}")
        X, Y, Z = v["dims"]
        if len(buf) != X * Y * Z:
            raise SystemExit(f"ERROR: {ds}: {len(buf)} bytes != {X}*{Y}*{Z}")
        if bst["present_blocks"] != v["objects"] or bst["absent_blocks"] != v["grid_blocks"] - v["objects"]:
            raise SystemExit(f"ERROR: {ds}: present={bst['present_blocks']} absent={bst['absent_blocks']}, "
                             f"pinned {v['objects']} listed of {v['grid_blocks']}")
        st = volume_stats(buf)
        check_regime(ds, st)
        sha = hashlib.sha256(buf).hexdigest()
        if sha in digests:
            raise SystemExit(f"ERROR: {ds} duplicates {digests[sha]}")
        digests[sha] = ds
        name = f"{ds}__er_pred_s4_z{Z}_y{Y}_x{X}.u8"
        expected_names.add(name)
        out = samples_dir / name
        tmp = out.with_suffix(".u8.part")
        tmp.write_bytes(buf)
        os.replace(tmp, out)
        rel = out.relative_to(args.data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(buf), "value_count": X * Y * Z,
            "shape": [Z, Y, X], "axes": ["z", "y", "x"], "source_dataset": ds,
            "source_array": f"{ds}/{ds}.n5/{ARRAY}",
            "listed_blocks": bst["present_blocks"], "absent_blocks": bst["absent_blocks"],
            "absent_block_voxel_share": round(bst["absent_voxels"] / (X * Y * Z), 6),
            "min": st["min"], "max": st["max"], "median": st["median"],
            "zero_share": round(st["zero_share"], 6), "mode_value": st["mode_value"],
            "mode_share": round(st["mode_share"], 6), "distinct_values": st["distinct_values"],
            "above_127_voxels": st["above_127_voxels"],
            "padded_edge_blocks": bst["padded_edge_blocks"],
            "truncated_edge_blocks": bst["truncated_edge_blocks"],
            "sha256": sha,
        }
        rows.append(row)
        stats_out.append(row)
        print(f"sample {name} bytes={len(buf)} listed={bst['present_blocks']} absent={bst['absent_blocks']} "
              f"absent_voxel_share={bst['absent_voxels'] / (X * Y * Z):.4f} max={st['max']} "
              f"zero_share={st['zero_share']:.4f} mode={st['mode_value']}@{st['mode_share']:.4f} "
              f"distinct={st['distinct_values']} gt127={st['above_127_voxels']}")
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
