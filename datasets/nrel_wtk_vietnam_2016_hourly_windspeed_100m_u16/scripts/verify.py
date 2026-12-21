#!/usr/bin/env python3
"""Independent verification of the built 100 m wind-speed samples.

Re-derives every selected chunk address with its own minimal, pruned walk of
the version-1 chunk B-tree (starting from the pinned root, reading raw bytes
from the range cache, not through h5range.H5File), re-derives coordinates from
the pinned /coordinates B-tree root, re-extracts every site column element by
element with struct, and compares against the written samples, the index and
the manifest. Re-applies the missing-value policy (any 65535 fill or a
constant series excludes the site) both ways, checks the zero tail of the
last time chunk, and rejects degenerate or implausible output.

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
from collections import Counter
from pathlib import Path

DATASET_ID = "nrel_wtk_vietnam_2016_hourly_windspeed_100m_u16"
SERIES_ID = "windspeed_100m_u16"
BTREE_ROOT = 488323515520
COORD_BTREE_ROOT = 83237400
COORD_CHUNK_ROWS = 249996
TIME_INDEX = (6144, 219600)  # contiguous S25 [8784]
DIMS = (8784, 1037610)
CHUNK = (1344, 744)
CHUNK_BYTES = CHUNK[0] * CHUNK[1] * 2
N_FULL = DIMS[1] // CHUNK[1]
COLUMNS = [(2 * i + 1) * N_FULL // 64 for i in range(32)]  # 21 .. 1372
OFFSETS = list(range(2, CHUNK[1], 4))  # 2, 6, ..., 742 (186 per column)
FILL = 65535
PLAUSIBLE_MAX = 10000  # 100 m/s at 100 m: beyond any WRF 2 km typhoon value
MIN_DISTINCT = 100
MAX_MODE_FRACTION = 0.2
RANGE_RE = re.compile(r"^(\d+)_(\d+)\.bin$")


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


def node_entries(cache, addr):
    """(level, [(key_origin_tuple, size, mask, child)], right_key) of a 2-D
    dataset chunk B-tree node (keys: u32 size, u32 mask, 3 x u64 offsets)."""
    head = cache.read(addr, 24)
    if head[:4] != b"TREE" or head[4] != 1:
        raise SystemExit(f"FAIL: bad B-tree node at {addr}")
    level = head[5]
    used = struct.unpack_from("<H", head, 6)[0]
    entry = 4 + 4 + 3 * 8 + 8
    body = cache.read(addr + 24, used * entry + 32)
    ents = []
    for i in range(used):
        size, mask, a0, a1, e0, child = struct.unpack_from("<IIQQQQ", body, i * entry)
        if e0:
            raise SystemExit(f"FAIL: nonzero element key at node {addr}")
        ents.append(((a0, a1), size, mask, child))
    right = struct.unpack_from("<QQ", body, used * entry + 8)
    return level, ents, right


def walk_pruned(cache, root, wanted):
    """{origin: (addr, size, mask)} for wanted origins, descending only into
    children whose key interval [key_i, key_{i+1}) can hold one of them."""
    wanted = sorted(wanted)
    out = {}
    stack = [root]
    while stack:
        level, ents, right = node_entries(cache, stack.pop())
        for i, (k, size, mask, child) in enumerate(ents):
            if level:
                hi = ents[i + 1][0] if i + 1 < len(ents) else None
                j = bisect.bisect_left(wanted, k)
                if j < len(wanted) and (hi is None or wanted[j] < hi):
                    stack.append(child)
            elif k in wanted:
                out[k] = (child, size, mask)
    return out


def main():
    root, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    cache = Cache(root / "downloads" / DATASET_ID / "ranges")
    t_origins = list(range(0, DIMS[0], CHUNK[0]))
    wanted = {(t0, c * CHUNK[1]) for t0 in t_origins for c in COLUMNS}
    leaves = walk_pruned(cache, BTREE_ROOT, wanted)
    if set(leaves) != wanted:
        raise SystemExit(f"FAIL: pruned walk found {len(leaves)} of {len(wanted)} chunks")
    for o, (_a, size, mask) in leaves.items():
        if size != CHUNK_BYTES or mask:
            raise SystemExit(f"FAIL: chunk {o} size={size} mask={mask}")
    # coordinates: chunked float32 [1037610, 2], chunks [249996, 2]
    corigins = {(k * COORD_CHUNK_ROWS, 0) for k in range(-(-DIMS[1] // COORD_CHUNK_ROWS))}
    cleaves = walk_pruned(cache, COORD_BTREE_ROOT, corigins)
    if set(cleaves) != corigins:
        raise SystemExit("FAIL: coordinate B-tree")

    def latlon(gid):
        o = gid // COORD_CHUNK_ROWS * COORD_CHUNK_ROWS
        return struct.unpack("<ff", cache.read(cleaves[(o, 0)][0] + 8 * (gid - o), 8))

    traw = cache.read(*TIME_INDEX)
    t_first = traw[:25].split(b"\0", 1)[0].decode()
    t_last = traw[-25:].split(b"\0", 1)[0].decode()
    if t_first != "2016-01-01 00:00:00+00:00" or t_last != "2016-12-31 23:00:00+00:00":
        raise SystemExit(f"FAIL: time_index {t_first} .. {t_last}")

    stats = json.loads((root / "filtered" / DATASET_ID / "build_stats.json").read_text())
    excluded = {e["gid"] for e in stats["excluded_sites"]}
    rows = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl")]
    by_gid = {r["wtk_gid"]: r for r in rows}
    if len(by_gid) != len(rows):
        raise SystemExit("FAIL: duplicate gids in index")
    expected = [c * CHUNK[1] + s for c in COLUMNS for s in OFFSETS]
    if sorted(set(by_gid) | excluded) != sorted(expected) or set(by_gid) & excluded:
        raise SystemExit("FAIL: index gids do not match the fixed selection")

    digests = set()
    tot_bytes = tot_vals = 0
    for c in COLUMNS:
        s0 = c * CHUNK[1]
        chunks = []
        for t0 in t_origins:
            raw = cache.read(leaves[(t0, s0)][0], CHUNK_BYTES)
            n = min(CHUNK[0], DIMS[0] - t0)
            if n < CHUNK[0] and any(raw[2 * n * CHUNK[1]:]):
                raise SystemExit(f"FAIL: chunk ({t0},{s0}) tail rows are not zero fill")
            chunks.append((t0, n, raw))
        for s in OFFSETS:
            gid = s0 + s
            vals = []
            for t0, n, raw in chunks:
                for r in range(n):
                    vals.append(struct.unpack_from("<H", raw, 2 * (r * CHUNK[1] + s))[0])
            assert len(vals) == DIMS[0]
            lo, hi = min(vals), max(vals)
            bad = FILL in vals or lo == hi
            if gid in excluded:
                if not bad:
                    raise SystemExit(f"FAIL: gid {gid} excluded but satisfies policy")
                continue
            if bad:
                raise SystemExit(f"FAIL: gid {gid} violates policy but was kept")
            r = by_gid[gid]
            path = root / r["sample_path"]
            data = path.read_bytes()
            if data != struct.pack(f"<{len(vals)}H", *vals):
                raise SystemExit(f"FAIL: {path} differs from independent extraction")
            if path.name != f"gid_{gid:07d}.bin" or r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{path.name}":
                raise SystemExit(f"FAIL: bad sample path {r['sample_path']}")
            fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                     "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                     "sample_size_bytes": len(data), "value_count": len(vals), "min": lo, "max": hi,
                     "distinct_values": len(set(vals))}
            for k, v in fixed.items():
                if r.get(k) != v:
                    raise SystemExit(f"FAIL: gid {gid} index {k}={r.get(k)!r} want {v!r}")
            if hi > PLAUSIBLE_MAX:
                raise SystemExit(f"FAIL: gid {gid} max {hi} > {PLAUSIBLE_MAX} (0.01 m/s)")
            if len(set(vals)) < MIN_DISTINCT:
                raise SystemExit(f"FAIL: gid {gid} has only {len(set(vals))} distinct values")
            mode = Counter(vals).most_common(1)[0][1] / len(vals)
            if mode > MAX_MODE_FRACTION or abs(r["mode_fraction"] - mode) > 1e-6:
                raise SystemExit(f"FAIL: gid {gid} mode fraction {mode}")
            lat, lon = latlon(gid)
            if not (5.0 < lat < 27.0 and 96.0 < lon < 116.0):
                raise SystemExit(f"FAIL: gid {gid} outside the Vietnam domain ({lat}, {lon})")
            if abs(r["latitude"] - lat) > 6e-5 or abs(r["longitude"] - lon) > 6e-5:
                raise SystemExit(f"FAIL: gid {gid} coordinates")
            h = hashlib.sha256(data).hexdigest()
            if h in digests:
                raise SystemExit(f"FAIL: gid {gid} duplicates another sample")
            digests.add(h)
            tot_bytes += len(data)
            tot_vals += len(vals)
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
          f"chunks={len(leaves)}")


if __name__ == "__main__":
    main()
