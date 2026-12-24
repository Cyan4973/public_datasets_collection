#!/usr/bin/env python3
"""Independent verification for ooi_rca_optasense_quantx_das_unwrapped_phase_i32.

Re-derives every selected trace from the local HDF5 files with its own minimal
HDF5 walk (it does not import optasense_h5.py): superblock -> symbol-table
groups -> RawData object header -> version-1 chunk B-tree -> per-chunk
inflate + per-row byte-plane gather (inverse shuffle).  Then checks sample
bytes, index fields, the drop rule, stray files, floors, the 1 GB cap and the
manifest scope.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mmap
import statistics
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (CHUNK, DATA_PATH, DATASET_ID, FILES, MIN_DISTINCT, NLOCI, NTIME,  # noqa: E402
                    SELECTED_LOCI, SERIES_ID)


class VerifyError(RuntimeError):
    pass


def _messages(buf, addr):
    version, _r, nmsgs, _refs, hsize = struct.unpack_from("<BBHII", buf, addr)
    if version != 1:
        raise VerifyError(f"object header v{version} at {addr}")
    pending = [(addr + 16, hsize)]
    out = []
    while pending:
        start, size = pending.pop()
        end = start + size
        p = start
        while p + 8 <= end and len(out) < nmsgs:
            mtype, msize = struct.unpack_from("<HH", buf, p)
            body = bytes(buf[p + 8 : p + 8 + msize])
            out.append((mtype, body))
            if mtype == 0x10:
                pending.append(struct.unpack_from("<QQ", body, 0))
            p += 8 + msize
    if len(out) != nmsgs:
        raise VerifyError(f"object header at {addr}: {len(out)} of {nmsgs} messages")
    return out


def _child(buf, group_addr, name):
    stab = [b for t, b in _messages(buf, group_addr) if t == 0x11]
    if len(stab) != 1:
        raise VerifyError(f"no symbol table at {group_addr}")
    btree, heap = struct.unpack_from("<QQ", stab[0], 0)
    if bytes(buf[heap : heap + 4]) != b"HEAP":
        raise VerifyError("bad local heap")
    heap_data = struct.unpack_from("<Q", buf, heap + 24)[0]
    stack = [btree]
    while stack:
        node = stack.pop()
        if bytes(buf[node : node + 4]) != b"TREE":
            raise VerifyError("bad group tree node")
        level, used = struct.unpack_from("<BH", buf, node + 5)
        for i in range(used):
            child = struct.unpack_from("<Q", buf, node + 24 + 8 + 16 * i)[0]
            if level:
                stack.append(child)
                continue
            if bytes(buf[child : child + 4]) != b"SNOD":
                raise VerifyError("bad SNOD")
            nsym = struct.unpack_from("<H", buf, child + 6)[0]
            for k in range(nsym):
                name_off, oh = struct.unpack_from("<QQ", buf, child + 8 + 40 * k)
                s = heap_data + name_off
                e = buf.find(b"\x00", s)
                if bytes(buf[s:e]).decode("latin-1") == name:
                    return oh
    raise VerifyError(f"link {name!r} not found")


def rederive(path: Path, loci, shape=(NLOCI, NTIME), chunk=CHUNK, data_path=DATA_PATH) -> dict:
    """Return {locus: bytes} for the requested loci of the [locus, time] int32 dataset."""
    with path.open("rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as buf:
        if bytes(buf[:8]) != b"\x89HDF\r\n\x1a\n" or buf[8] != 0:
            raise VerifyError(f"{path.name}: not an HDF5 superblock-v0 file")
        if struct.unpack_from("<Q", buf, 40)[0] != len(buf):
            raise VerifyError(f"{path.name}: EOF address != file size")
        addr = struct.unpack_from("<Q", buf, 64)[0]
        for name in data_path:
            addr = _child(buf, addr, name)
        msgs = dict()
        for t, b in _messages(buf, addr):
            msgs.setdefault(t, b)
        space = msgs[0x01]
        rank = space[1]
        dims = struct.unpack_from(f"<{rank}Q", space, 8 if space[0] == 1 else 4)
        if tuple(dims) != tuple(shape):
            raise VerifyError(f"{path.name}: shape {dims} != {shape}")
        dt = msgs[0x03]
        if dt[0] & 0x0F != 0 or dt[1] & 0x01 or not dt[1] & 0x08 or struct.unpack_from("<I", dt, 4)[0] != 4:
            raise VerifyError(f"{path.name}: RawData is not little-endian signed int32")
        lay = msgs[0x08]
        if lay[0] != 3 or lay[1] != 2 or lay[2] != 3:
            raise VerifyError(f"{path.name}: unexpected layout message")
        btree = struct.unpack_from("<Q", lay, 3)[0]
        cdims = struct.unpack_from("<3I", lay, 11)
        if cdims != tuple(chunk) + (4,):
            raise VerifyError(f"{path.name}: chunk {cdims} != {chunk}")
        filt = msgs.get(0x0B, b"")
        if not filt or filt[0] != 1 or filt[1] != 2:
            raise VerifyError(f"{path.name}: expected a v1 pipeline of two filters")
        ids = []
        p = 8
        for _ in range(2):
            fid, nlen, _fl, nv = struct.unpack_from("<HHHH", filt, p)
            ids.append(fid)
            p += 8 + nlen + 4 * nv + (4 if nv % 2 else 0)
        if ids != [2, 1]:
            raise VerifyError(f"{path.name}: filters {ids} != shuffle, deflate")
        # chunk B-tree
        leaves = []
        stack = [btree]
        while stack:
            node = stack.pop()
            if bytes(buf[node : node + 4]) != b"TREE" or buf[node + 4] != 1:
                raise VerifyError(f"{path.name}: bad chunk tree node at {node}")
            level, used = struct.unpack_from("<BH", buf, node + 5)
            for i in range(used):
                base = node + 24 + 40 * i
                size, mask, o0, o1, o2 = struct.unpack_from("<IIQQQ", buf, base)
                child = struct.unpack_from("<Q", buf, base + 32)[0]
                if level:
                    stack.append(child)
                else:
                    leaves.append((o0, o1, o2, size, mask, child))
        cr, cc = chunk
        grid = {(a, b) for a in range(0, shape[0], cr) for b in range(0, shape[1], cc)}
        got = [(a, b) for a, b, _c, *_ in leaves]
        if len(got) != len(grid) or set(got) != grid or any(c for _a, _b, c, *_ in leaves):
            raise VerifyError(f"{path.name}: chunk index covers {len(set(got) & grid)} of {len(grid)} chunks")
        n = cr * cc
        want = sorted(set(loci))
        out = {r: bytearray(shape[1] * 4) for r in want}
        for a, b, _c, size, mask, child in sorted(leaves):
            rows = [r for r in want if a <= r < a + cr]
            if not rows:
                continue
            d = bytes(buf[child : child + size])
            if not mask & 2:
                d = zlib.decompress(d)
            if len(d) != n * 4:
                raise VerifyError(f"{path.name}: chunk ({a},{b}) inflates to {len(d)} bytes")
            width = min(cc, shape[1] - b)
            for r in rows:
                i = r - a
                seg = bytearray(cc * 4)
                if mask & 1:
                    seg[:] = d[i * cc * 4 : (i + 1) * cc * 4]
                else:
                    for plane in range(4):
                        seg[plane::4] = d[plane * n + i * cc : plane * n + (i + 1) * cc]
                out[r][b * 4 : (b + width) * 4] = seg[: width * 4]
        return {r: bytes(v) for r, v in out.items()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    if not data_root.is_absolute():
        data_root = Path(args.repo_root) / data_root
    manifest = tomllib.loads((Path(args.recipe_dir) / "manifest.toml").read_text())
    dl = data_root / "downloads" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_key = {}
    for r in rows:
        key = (r["source_file"], r["locus_index"])
        if key in by_key:
            raise VerifyError(f"duplicate index row {key}")
        by_key[key] = r
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                 "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": NTIME * 4,
                 "value_count": NTIME}
        for k, v in fixed.items():
            if r.get(k) != v:
                raise VerifyError(f"index row {key}: {k}={r.get(k)!r} != {v!r}")

    dropped = set()
    seen_sha = {}
    values_total = 0
    for listing_index, name, size in FILES:
        path = dl / name
        if path.stat().st_size != size:
            raise VerifyError(f"{name}: size {path.stat().st_size} != {size}")
        traces = rederive(path, SELECTED_LOCI)
        for locus in SELECTED_LOCI:
            payload = traces[locus]
            vals = struct.unpack(f"<{NTIME}i", payload)
            distinct = len(set(vals))
            key = (name, locus)
            if distinct < MIN_DISTINCT:
                dropped.add(key)
                if key in by_key:
                    raise VerifyError(f"{key}: degenerate trace ({distinct} distinct) present in index")
                continue
            r = by_key.get(key)
            if r is None:
                raise VerifyError(f"{key}: valid trace missing from index")
            sample = data_root / r["sample_path"]
            if sample.read_bytes() != payload:
                raise VerifyError(f"{key}: sample bytes differ from re-derived trace")
            sha = hashlib.sha256(payload).hexdigest()
            checks = {"sha256": sha, "min_value": min(vals), "max_value": max(vals),
                      "distinct_values": distinct, "source_listing_index": listing_index}
            for k, v in checks.items():
                if r.get(k) != v:
                    raise VerifyError(f"{key}: index {k}={r.get(k)!r} != {v!r}")
            if sha in seen_sha:
                raise VerifyError(f"{key}: identical bytes to {seen_sha[sha]}")
            seen_sha[sha] = key
            values_total += NTIME
        print(f"verified {name}", flush=True)

    recorded = {(d["source_file"], d["locus_index"]) for d in stats["dropped"]}
    if recorded != dropped:
        raise VerifyError(f"drop records {sorted(recorded)} != re-derived drops {sorted(dropped)}")
    expected_keys = {(n, l) for _i, n, _s in FILES for l in SELECTED_LOCI} - dropped
    if set(by_key) != expected_keys:
        raise VerifyError(f"index keys differ from expected selection ({len(by_key)} vs {len(expected_keys)})")

    series_dir = data_root / "samples" / DATASET_ID
    on_disk = {str(p.relative_to(data_root)) for p in series_dir.rglob("*") if p.is_file()}
    indexed = {r["sample_path"] for r in rows}
    if on_disk != indexed:
        raise VerifyError(f"stray or missing sample files: {sorted(on_disk ^ indexed)[:5]}")

    total = sum(r["sample_size_bytes"] for r in rows)
    median_values = statistics.median(r["value_count"] for r in rows)
    if not (values_total >= 10_000 or total >= 100_000) or median_values < 1000:
        raise VerifyError("acceptance floors not met")
    if total > 1_000_000_000:
        raise VerifyError(f"primary output {total} exceeds 1 GB")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise VerifyError("manifest lacks the primary series")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        raise VerifyError(f"manifest scope {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
                          f"!= realized {len(rows)}/{total}")
    print(f"verify ok: samples={len(rows)} bytes={total} values={values_total} dropped={len(dropped)}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except VerifyError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1)
