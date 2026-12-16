#!/usr/bin/env python3
"""Independent verification of the built cloud-type samples.

Re-derives every selected chunk address with its own minimal walk of the
version-1 chunk B-tree (starting from the pinned root, reading raw bytes from
the range cache, not through h5range.H5File; every leaf is visited and
counted), decodes each selected chunk with struct as signed int8, re-gathers
every site column, and compares against the written samples, the index and
the manifest. Re-applies the code-table check, the fill-tail check and the
site policy (N/A fraction > 0.80 or constant -> excluded) in both directions,
and rejects duplicate or degenerate output.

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

DATASET_ID = "nrel_nsrdb_goes_v322_cloud_type_codes_i8"
SERIES_ID = "cloud_type_i8"
FILE_SIZE = 1599024650686
BTREE_ROOT = 1562681797870
DIMS = (17520, 2018267)
CHUNK = (2000, 1000)
CHUNK_BYTES = CHUNK[0] * CHUNK[1]
COLUMNS = [40 + 80 * i for i in range(25)]
OFFSETS = list(range(3, 1000, 6))
META_ADDR, META_ROW = 444144, 130
VALID = set([-15] + list(range(13)))
MAX_NA = 0.80
NEAR_DUP_PERCENT = 95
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
        if off + n > FILE_SIZE:
            raise SystemExit(f"FAIL: read beyond EOF at {off}+{n}")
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
                if size != CHUNK_BYTES or mask or e0 or t0 % CHUNK[0] or s0 % CHUNK[1]:
                    raise SystemExit(f"FAIL: leaf ({t0},{s0}) size={size} mask={mask}")
                if (t0, s0) in out:
                    raise SystemExit(f"FAIL: duplicate leaf ({t0},{s0})")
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

    stats = json.loads((root / "filtered" / DATASET_ID / "build_stats.json").read_text())
    excluded = {e["gid"] for e in stats["excluded_sites"]}
    rows = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl")]
    by_gid = {r["nsrdb_gid"]: r for r in rows}
    if len(by_gid) != len(rows):
        raise SystemExit("FAIL: duplicate gids in index")
    expected = [c * CHUNK[1] + s for c in COLUMNS for s in OFFSETS]
    if sorted(set(by_gid) | excluded) != sorted(expected) or set(by_gid) & excluded:
        raise SystemExit("FAIL: index gids do not match the fixed selection")

    digests = set()
    tot_bytes = tot_vals = tot_na = 0
    for c in COLUMNS:
        s0 = c * CHUNK[1]
        chunks = []
        for t0 in t_origins:
            if (t0, s0) not in leaves:
                raise SystemExit(f"FAIL: no leaf for chunk ({t0},{s0})")
            vals = struct.unpack(f"<{CHUNK_BYTES}b", cache.read(leaves[(t0, s0)], CHUNK_BYTES))
            n = min(CHUNK[0], DIMS[0] - t0)
            if any(vals[n * CHUNK[1]:]):
                raise SystemExit(f"FAIL: chunk ({t0},{s0}) fill tail not zero")
            if not set(vals[:n * CHUNK[1]]) <= VALID:
                raise SystemExit(f"FAIL: chunk ({t0},{s0}) codes {sorted(set(vals) - VALID)}")
            chunks.append((n, vals))
        kept_here = []  # ints of the column's kept series, gid order
        for s in OFFSETS:
            gid = s0 + s
            series = []
            for n, vals in chunks:
                series.extend(vals[s:n * CHUNK[1]:CHUNK[1]])
            assert len(series) == DIMS[0]
            na = series.count(-15) / len(series)
            distinct = len(set(series))
            packed = struct.pack(f"<{len(series)}b", *series)
            h = hashlib.sha256(packed).hexdigest()
            # policy (gid order): N/A > 0.80, constant, byte-identical to an earlier kept site,
            # or identical at >= 95 % of time steps to an earlier kept site of the same column
            bad = na > MAX_NA or distinct < 2 or h in digests
            if not bad:
                me = int.from_bytes(packed, "little")
                for other in kept_here:
                    if (me ^ other).to_bytes(len(packed), "little").count(0) * 100 >= NEAR_DUP_PERCENT * len(packed):
                        bad = True
                        break
            if gid in excluded:
                if not bad:
                    raise SystemExit(f"FAIL: gid {gid} excluded but satisfies policy")
                continue
            if bad:
                raise SystemExit(f"FAIL: gid {gid} violates policy but was kept")
            r = by_gid[gid]
            path = root / r["sample_path"]
            data = path.read_bytes()
            if data != packed:
                raise SystemExit(f"FAIL: {path} differs from independent extraction")
            if path.name != f"gid_{gid:07d}.bin" or r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{path.name}":
                raise SystemExit(f"FAIL: bad sample path {r['sample_path']}")
            fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                     "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                     "sample_size_bytes": len(data), "value_count": len(series),
                     "min": min(series), "max": max(series), "distinct_codes": distinct}
            for k, v in fixed.items():
                if r.get(k) != v:
                    raise SystemExit(f"FAIL: gid {gid} index {k}={r.get(k)!r} want {v!r}")
            if abs(r["na_fraction"] - na) > 1e-6:
                raise SystemExit(f"FAIL: gid {gid} na_fraction")
            lat, lon = struct.unpack("<ff", cache.read(META_ADDR + META_ROW * gid, 8))
            if abs(r["latitude"] - lat) > 0.006 or abs(r["longitude"] - lon) > 0.006:
                raise SystemExit(f"FAIL: gid {gid} coordinates")
            if not (-25 < lat < 65 and -185 < lon < -20):
                raise SystemExit(f"FAIL: gid {gid} outside the NSRDB GOES domain ({lat}, {lon})")
            digests.add(h)
            kept_here.append(int.from_bytes(packed, "little"))
            tot_bytes += len(data)
            tot_vals += len(series)
            tot_na += series.count(-15)
    files = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if len(files) != len(rows):
        raise SystemExit(f"FAIL: {len(files)} sample files vs {len(rows)} index rows")
    if len(rows) < 1000:
        raise SystemExit(f"FAIL: only {len(rows)} samples kept")

    man = tomllib.loads((recipe / "manifest.toml").read_text())
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        raise SystemExit("FAIL: manifest primary series")
    if prim[0]["sample_count"] != len(rows) or prim[0]["total_size_bytes"] != tot_bytes:
        raise SystemExit(f"FAIL: manifest claims {prim[0]['sample_count']} / {prim[0]['total_size_bytes']}, "
                         f"realized {len(rows)} / {tot_bytes}")
    print(f"verify ok samples={len(rows)} excluded={len(excluded)} values={tot_vals} bytes={tot_bytes} "
          f"na_fraction={tot_na / tot_vals:.6f} leaves={len(leaves)}")


if __name__ == "__main__":
    main()
