#!/usr/bin/env python3
"""Independently re-derive every selected RFS-DSS scan and check the output.

This module does not import dss_h5.py.  It carries its own minimal walk of the
HDF5 structures it needs (superblock v0 -> root local heap/SNOD -> /data v1
object header -> v1 chunk B-tree, iterated with an explicit stack), inflates
chunks with zlib.decompress, and cuts the wanted rows out of each chunk with a
per-row copy.  The selection rule (r > 0, r % STRIDE == 0), the drop policy
(non-finite or constant rows are dropped) and every output byte are then
checked against the sample files, the index and the manifest.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import mmap
import statistics
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATASET_ID, FILES, NCOLS, SERIES_ID, STRIDE, sample_name  # noqa: E402

INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


class VerifyError(Exception):
    pass


def u(fmt, buf, pos=0):
    return struct.unpack_from(fmt, buf, pos)


def header_messages(buf, addr):
    """Yield (type, body) of a version-1 object header, following continuations."""
    if buf[addr] != 1:
        raise VerifyError(f"object header version {buf[addr]} at {addr}")
    nmsgs, = u("<H", buf, addr + 2)
    hsize, = u("<I", buf, addr + 8)
    pending = [(addr + 16, hsize)]
    out = []
    while pending:
        start, size = pending.pop()
        pos = start
        while pos + 8 <= start + size and len(out) < nmsgs:
            mtype, msize = u("<HH", buf, pos)
            body = bytes(buf[pos + 8 : pos + 8 + msize])
            out.append((mtype, body))
            if mtype == 0x10:
                pending.append(u("<QQ", body))
            pos += 8 + msize
    if len(out) != nmsgs:
        raise VerifyError(f"object header at {addr}: {len(out)} of {nmsgs} messages")
    return out


def find_link(buf, name):
    if bytes(buf[:8]) != b"\x89HDF\r\n\x1a\n" or buf[8] != 0:
        raise VerifyError("not an HDF5 superblock v0 file")
    btree, heap = u("<QQ", buf, 80)
    if bytes(buf[heap : heap + 4]) != b"HEAP":
        raise VerifyError("root local heap missing")
    hsize, _free, haddr = u("<QQQ", buf, heap + 8)
    names = bytes(buf[haddr : haddr + hsize])
    stack = [btree]
    while stack:
        node = stack.pop()
        if bytes(buf[node : node + 4]) != b"TREE" or buf[node + 4] != 0:
            raise VerifyError("group B-tree node expected")
        level = buf[node + 5]
        used, = u("<H", buf, node + 6)
        for i in range(used):
            child, = u("<Q", buf, node + 24 + 8 + 16 * i)
            if level:
                stack.append(child)
                continue
            if bytes(buf[child : child + 4]) != b"SNOD":
                raise VerifyError("SNOD expected")
            nsym, = u("<H", buf, child + 6)
            for k in range(nsym):
                noff, ohdr = u("<QQ", buf, child + 8 + 40 * k)
                if names[noff : names.index(b"\x00", noff)].decode() == name:
                    return ohdr
    raise VerifyError(f"link {name!r} not found")


def data_layout(buf):
    msgs = header_messages(buf, find_link(buf, "data"))
    dims = chunk = btree = None
    dtype_ok = False
    filters = None
    for mtype, body in msgs:
        if mtype == 0x01:
            rank = body[1]
            off = 8 if body[0] == 1 else 4
            dims = u(f"<{rank}Q", body, off)
        elif mtype == 0x03:
            size, = u("<I", body, 4)
            dtype_ok = (body[0] & 0x0F) == 1 and size == 4 and not (body[1] & 0x41)
        elif mtype == 0x08:
            if body[0] != 3 or body[1] != 2:
                raise VerifyError("chunked layout v3 expected")
            btree, = u("<Q", body, 3)
            chunk = u(f"<{body[2]}I", body, 11)
        elif mtype == 0x0B:
            nf = body[1]
            filters = []
            pos = 8 if body[0] == 1 else 2
            for _ in range(nf):
                if body[0] == 1:
                    fid, nlen, _fl, nv = u("<HHHH", body, pos)
                    pos += 8 + nlen + 4 * nv + (4 if nv % 2 else 0)
                else:
                    fid, = u("<H", body, pos)
                    _fl, nv = u("<HH", body, pos + 2)
                    pos += 6 + 4 * nv
                filters.append(fid)
    if not dtype_ok:
        raise VerifyError("/data is not little-endian IEEE float32")
    if filters != [1]:
        raise VerifyError(f"/data filters {filters} != [deflate]")
    return dims, chunk, btree


def chunk_leaves(buf, btree, ndims):
    ksize = 8 + 8 * ndims
    leaves = []
    stack = [btree]
    while stack:
        node = stack.pop()
        if bytes(buf[node : node + 4]) != b"TREE" or buf[node + 4] != 1:
            raise VerifyError("chunk B-tree node expected")
        level = buf[node + 5]
        used, = u("<H", buf, node + 6)
        pos = node + 24
        for _ in range(used):
            stored, mask = u("<II", buf, pos)
            offs = u(f"<{ndims}Q", buf, pos + 8)
            child, = u("<Q", buf, pos + ksize)
            pos += ksize + 8
            if level:
                stack.append(child)
            else:
                if mask:
                    raise VerifyError("chunk with skipped filters")
                leaves.append((offs[0], offs[1], stored, child))
    return leaves


def rederive(path, nrows, want_chunk):
    """Return {row: bytes} for every selected row of /data."""
    with open(path, "rb") as fh:
        buf = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        dims, chunk, btree = data_layout(buf)
        if tuple(dims) != (nrows, NCOLS) or tuple(chunk) != tuple(want_chunk):
            raise VerifyError(f"{path.name}: dims {dims} chunk {chunk}")
        cr, cc, es = chunk
        leaves = chunk_leaves(buf, btree, len(chunk))
        grid = {(a, b) for a in range(0, nrows, cr) for b in range(0, NCOLS, cc)}
        if len(leaves) != len(grid) or {(a, b) for a, b, _s, _p in leaves} != grid:
            raise VerifyError(f"{path.name}: incomplete chunk grid")
        rows = {r: bytearray(NCOLS * 4) for r in range(STRIDE, nrows, STRIDE)}
        for a, b, stored, ptr in leaves:
            mine = [r for r in range(a, min(a + cr, nrows)) if r in rows]
            if not mine:
                continue
            payload = zlib.decompress(bytes(buf[ptr : ptr + stored]))
            if len(payload) != cr * cc * es:
                raise VerifyError("bad chunk size")
            ncol = min(cc, NCOLS - b)
            for r in mine:
                src = (r - a) * cc * es
                rows[r][b * 4 : (b + ncol) * 4] = payload[src : src + ncol * 4]
        buf.close()
    return {r: bytes(v) for r, v in rows.items()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data_dir = Path(args.data_dir)
    data_root = data_dir if data_dir.is_absolute() else Path(args.repo_root) / data_dir
    dl = data_root / "downloads" / DATASET_ID
    sdir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())

    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {rec["sample_path"]: rec for rec in index}
    if len(by_path) != len(index):
        raise VerifyError("duplicate sample_path in index")

    expected_paths = []
    dropped = []
    zero_fracs = []
    hashes = set()
    for part, fname, size, nrows, chunk, _t0, _t1 in FILES:
        path = dl / fname
        if path.stat().st_size != size:
            raise VerifyError(f"{fname}: size {path.stat().st_size} != {size}")
        rows = rederive(path, nrows, chunk)
        for r in sorted(rows):
            raw = rows[r]
            vals = struct.unpack(f"<{NCOLS}f", raw)
            if not all(math.isfinite(x) for x in vals):
                dropped.append({"file": part, "row": r, "reason": "non-finite value"})
                continue
            lo, hi = min(vals), max(vals)
            if lo == hi:
                dropped.append({"file": part, "row": r, "reason": "constant row"})
                continue
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(part, r)}"
            expected_paths.append(rel)
            rec = by_path.get(rel)
            if rec is None:
                raise VerifyError(f"missing index record for {rel}")
            got = (data_root / rel).read_bytes()
            if got != raw:
                raise VerifyError(f"{rel}: sample bytes differ from independent re-derivation")
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
                    "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": NCOLS * 4,
                    "value_count": NCOLS, "source_file": fname, "source_row": r,
                    "min": lo, "max": hi, "sha256": hashlib.sha256(raw).hexdigest()}
            for k, v in want.items():
                if rec.get(k) != v:
                    raise VerifyError(f"{rel}: index {k}={rec.get(k)!r} != {v!r}")
            for k in INDEX_KEYS:
                if k not in rec:
                    raise VerifyError(f"{rel}: index lacks {k}")
            if rec["sha256"] in hashes:
                raise VerifyError(f"{rel}: duplicate sample content")
            hashes.add(rec["sha256"])
            zero_fracs.append(sum(1 for x in vals if x == 0.0) / NCOLS)
        print(f"{part}: re-derived {len(rows)} selected rows")

    if sorted(expected_paths) != sorted(by_path):
        raise VerifyError("index records do not match the re-derived selection")
    on_disk = sorted(f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sdir.iterdir())
    if on_disk != sorted(expected_paths):
        raise VerifyError("stray or missing files in the sample directory")
    if sorted(json.dumps(d, sort_keys=True) for d in dropped) != sorted(json.dumps(d, sort_keys=True) for d in stats["dropped"]):
        raise VerifyError(f"drop records differ: verify={dropped} build={stats['dropped']}")

    count = len(expected_paths)
    total = count * NCOLS * 4
    values = count * NCOLS
    manifest = tomllib.loads((Path(args.recipe_dir) / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise VerifyError("manifest lacks the primary series")
    if series[0]["sample_count"] != count or series[0]["total_size_bytes"] != total:
        raise VerifyError(f"manifest scope {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
                          f"!= realized {count}/{total}")
    if values < 10_000 or statistics.median([NCOLS] * count) < 1000:
        raise VerifyError("below repository floors")
    if total > 1_000_000_000:
        raise VerifyError("primary output exceeds 1 GB")
    print(f"verify ok: samples={count} bytes={total} values={values} dropped={len(dropped)} "
          f"zero_fraction mean={sum(zero_fracs) / count:.4f} max={max(zero_fracs):.4f} "
          f"samples_over_50pct_zero={sum(1 for z in zero_fracs if z > 0.5)}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except VerifyError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1)
