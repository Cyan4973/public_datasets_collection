#!/usr/bin/env python3
"""Independent verification of the built GHI samples.

Re-derives every selected chunk address with its own minimal walk of the
version-1 chunk B-tree (starting from the pinned root, reading raw bytes from
the range cache, not through h5range.H5File), re-extracts every site column
element by element with struct, and compares against the written samples, the
index and the manifest. Re-applies the missing-value policy and rejects
degenerate output.

Usage: verify.py <data_root> <recipe_dir>
"""
from __future__ import annotations

import bisect
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nrel_nsrdb_vietnam_2016_hourly_ghi_i16"
SERIES_ID = "ghi_i16"
FILE_SIZE = 6428546554
BTREE_ROOT = 3572655762
DIMS = (8784, 75361)
CHUNK = (1344, 744)
CHUNK_BYTES = CHUNK[0] * CHUNK[1] * 2
COLUMNS = [1 + 3 * i for i in range(34)]
OFFSETS = list(range(3, 744, 6))
VALID_MIN, VALID_MAX = 0, 1500
RANGE_RE = re.compile(r"^(\d+)_(\d+)\.bin$")
LOCAL_MIDNIGHT_UTC_HOUR = 17  # Vietnam is UTC+7; GHI must be 0 at 00:00 local


class Cache:
    def __init__(self, d: Path):
        items = []
        for name in os.listdir(d):
            m = RANGE_RE.match(name)
            if m:
                items.append((int(m.group(1)), int(m.group(2)), d / name))
        items.sort()
        self.items = items
        self.starts = [i[0] for i in items]
        self.maxlen = max(i[1] for i in items)

    def read(self, off, n):
        i = bisect.bisect_right(self.starts, off) - 1
        while i >= 0:
            s, ln, p = self.items[i]
            if off + n <= s + ln:
                with open(p, "rb") as fh:
                    fh.seek(off - s)
                    b = fh.read(n)
                if len(b) == n:
                    return b
            if s + self.maxlen < off:
                break
            i -= 1
        raise SystemExit(f"FAIL: bytes {off}+{n} not in range cache")


def walk_btree(cache):
    """{(t0, s0): addr} for every leaf of the 3-D-key chunk B-tree."""
    out = {}
    stack = [BTREE_ROOT]
    while stack:
        addr = stack.pop()
        head = cache.read(addr, 24)
        if head[:4] != b"TREE" or head[4] != 1:
            raise SystemExit(f"FAIL: bad B-tree node at {addr}")
        level = head[5]
        used = struct.unpack_from("<H", head, 6)[0]
        entry = 4 + 4 + 3 * 8 + 8  # size, mask, 3 offsets, child
        body = cache.read(addr + 24, used * entry + 32)
        for i in range(used):
            size, mask, t0, s0, e0, child = struct.unpack_from("<IIQQQQ", body, i * entry)
            if level:
                stack.append(child)
            else:
                if size != CHUNK_BYTES or mask or e0:
                    raise SystemExit(f"FAIL: leaf ({t0},{s0}) size={size} mask={mask}")
                out[(t0, s0)] = child
    return out


def main():
    root, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    cache = Cache(root / "downloads" / DATASET_ID / "ranges")
    leaves = walk_btree(cache)
    t_origins = list(range(0, DIMS[0], CHUNK[0]))
    n_cols = -(-DIMS[1] // CHUNK[1])
    if len(leaves) != len(t_origins) * n_cols:
        raise SystemExit(f"FAIL: {len(leaves)} B-tree leaves")
    coords_raw = cache.read(2187178, DIMS[1] * 8)  # /coordinates contiguous float32 [75361, 2]

    stats = json.loads((root / "filtered" / DATASET_ID / "build_stats.json").read_text())
    excluded = {e["gid"] for e in stats["excluded_sites"]}
    rows = [json.loads(l) for l in open(root / "index" / DATASET_ID / "samples.jsonl")]
    by_gid = {r["nsrdb_gid"]: r for r in rows}
    if len(by_gid) != len(rows):
        raise SystemExit("FAIL: duplicate gids in index")
    expected = [c * CHUNK[1] + s for c in COLUMNS for s in OFFSETS]
    if sorted(set(by_gid) | excluded) != sorted(expected) or set(by_gid) & excluded:
        raise SystemExit("FAIL: index gids do not match the fixed selection")

    digests = set()
    tot_bytes = tot_vals = tot_zero = 0
    hour_fail = 0
    for c in COLUMNS:
        s0 = c * CHUNK[1]
        chunks = []
        for t0 in t_origins:
            if (t0, s0) not in leaves:
                raise SystemExit(f"FAIL: no leaf for chunk ({t0},{s0})")
            chunks.append((t0, cache.read(leaves[(t0, s0)], CHUNK_BYTES)))
        for s in OFFSETS:
            gid = s0 + s
            vals = []
            for t0, raw in chunks:
                for r in range(min(CHUNK[0], DIMS[0] - t0)):
                    vals.append(struct.unpack_from("<h", raw, 2 * (r * CHUNK[1] + s))[0])
            assert len(vals) == DIMS[0]
            lo, hi = min(vals), max(vals)
            bad = lo < VALID_MIN or hi > VALID_MAX or lo == hi
            if gid in excluded:
                if not bad:
                    raise SystemExit(f"FAIL: gid {gid} excluded but satisfies policy")
                continue
            if bad:
                raise SystemExit(f"FAIL: gid {gid} violates policy but was kept")
            r = by_gid[gid]
            path = root / r["sample_path"]
            data = path.read_bytes()
            want = struct.pack(f"<{len(vals)}h", *vals)
            if data != want:
                raise SystemExit(f"FAIL: {path} differs from independent extraction")
            if path.name != f"gid_{gid:05d}.bin" or r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{path.name}":
                raise SystemExit(f"FAIL: bad sample path {r['sample_path']}")
            fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                     "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                     "sample_size_bytes": len(data), "value_count": len(vals), "min": lo, "max": hi}
            for k, v in fixed.items():
                if r.get(k) != v:
                    raise SystemExit(f"FAIL: gid {gid} index {k}={r.get(k)!r} want {v!r}")
            zf = vals.count(0) / len(vals)
            if abs(r["zero_fraction"] - zf) > 1e-6 or not 0.3 <= zf <= 0.7:
                raise SystemExit(f"FAIL: gid {gid} zero fraction {zf}")
            lat, lon = struct.unpack_from("<ff", coords_raw, 8 * gid)
            if abs(r["latitude"] - lat) > 0.006 or abs(r["longitude"] - lon) > 0.006:
                raise SystemExit(f"FAIL: gid {gid} coordinates")
            if len(set(vals)) < 200:
                raise SystemExit(f"FAIL: gid {gid} has only {len(set(vals))} distinct values")
            if any(vals[d * 24 + LOCAL_MIDNIGHT_UTC_HOUR] for d in range(DIMS[0] // 24)):
                hour_fail += 1
            h = hashlib.sha256(data).hexdigest()
            if h in digests:
                raise SystemExit(f"FAIL: gid {gid} duplicates another sample")
            digests.add(h)
            tot_bytes += len(data)
            tot_vals += len(vals)
            tot_zero += vals.count(0)
    if hour_fail:
        raise SystemExit(f"FAIL: {hour_fail} samples have nonzero GHI at local midnight")
    files = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if len(files) != len(rows):
        raise SystemExit(f"FAIL: {len(files)} sample files vs {len(rows)} index rows")

    man = tomllib.loads((recipe / "manifest.toml").read_text())
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        raise SystemExit("FAIL: manifest primary series")
    if prim[0]["sample_count"] != len(rows) or prim[0]["total_size_bytes"] != tot_bytes:
        raise SystemExit(f"FAIL: manifest claims {prim[0]['sample_count']} / {prim[0]['total_size_bytes']}, "
                         f"realized {len(rows)} / {tot_bytes}")
    print(f"verify ok samples={len(rows)} excluded={len(excluded)} values={tot_vals} bytes={tot_bytes} "
          f"zero_fraction={tot_zero / tot_vals:.4f} leaves={len(leaves)}")


if __name__ == "__main__":
    main()
