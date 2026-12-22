#!/usr/bin/env python3
"""Metadata probe (author phase only; not used by build/verify).

Walks the HDF5 metadata of selected remote files with small HTTP range
requests issued through curl (so the user's ~/.curlrc proxy applies), using
the same scripts/h5lite.py reader as the build. Reports per-overpotential
order-snapshot counts and time ranges, checks the datatype/layout/filters of
sampled datasets, and optionally decodes a few snapshots to report fill.

Usage: python3 probe.py [--decode] 333K 328K
"""
from __future__ import annotations

import argparse
import json
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
import h5lite  # noqa: E402

BASE = "https://archive.materialscloud.org/api/records/wdb6d-y2096/files/{name}/content"
N = 40401


class RangeSource:
    def __init__(self, url: str, block: int = 8192) -> None:
        self.url = url
        self.block = block
        self.cache: dict[int, bytes] = {}
        self.fetched = 0
        self.requests = 0

    def _fetch(self, start: int, end: int) -> bytes:
        self.requests += 1
        out = subprocess.run(
            ["curl", "-sfL", "--max-time", "120", "--retry", "3", "-r", f"{start}-{end}", self.url],
            check=True,
            capture_output=True,
        ).stdout
        self.fetched += len(out)
        return out

    def read(self, offset: int, length: int) -> bytes:
        if length > 4 * self.block:
            return self._fetch(offset, offset + length - 1)
        first, last = offset // self.block, (offset + length - 1) // self.block
        parts = []
        for b in range(first, last + 1):
            if b not in self.cache:
                self.cache[b] = self._fetch(b * self.block, b * self.block + self.block - 1)
            parts.append(self.cache[b])
        buf = b"".join(parts)
        rel = offset - first * self.block
        return buf[rel : rel + length]


def stats(raw: bytes) -> dict:
    vals = struct.unpack(f"<{N}d", raw)
    counts: dict[float, int] = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    top_v, top_c = max(counts.items(), key=lambda kv: kv[1])
    return {
        "min": min(vals),
        "max": max(vals),
        "distinct": len(counts),
        "zeros": counts.get(0.0, 0),
        "ones": counts.get(1.0, 0),
        "top_value": top_v,
        "top_frac": round(top_c / N, 4),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("temps", nargs="+")
    ap.add_argument("--decode", action="store_true", help="decode first/second/last order snapshot per group")
    ap.add_argument("--check-all-headers", action="store_true")
    args = ap.parse_args()
    for temp in args.temps:
        src = RangeSource(BASE.format(name=f"{temp}.h5"))
        h5 = h5lite.H5File(src)
        root = h5.list_group(h5.root_entry)
        report = {"file": f"{temp}.h5", "root": sorted(root), "groups": {}}
        for ovp in sorted(k for k in root if k != "coordinates"):
            grp = h5.list_group(root[ovp])
            order = h5.list_group(grp["order"])
            times = sorted(order, key=float)
            g = {"fields": sorted(grp), "n_order": len(times), "t_first": times[0], "t_last": times[-1]}
            to_check = times if args.check_all_headers else [times[0], times[1], times[-1]]
            chunk_dims = set()
            for t in to_check:
                info = h5.dataset_info(order[t])
                h5lite.check_f64_deflate_1d(info, N)
                chunk_dims.add(info["layout"]["chunk_dims"])
            g["chunk_dims"] = sorted(chunk_dims)
            if args.decode:
                g["decoded"] = {}
                for t in [times[0], times[1], times[len(times) // 2], times[-1]]:
                    info = h5.dataset_info(order[t])
                    g["decoded"][t] = stats(h5lite.read_f64_1d(h5, info, N))
            report["groups"][ovp] = g
            print(json.dumps({ovp: g}), flush=True)
        report["bytes_fetched"] = src.fetched
        report["requests"] = src.requests
        print(json.dumps({"file": report["file"], "root": report["root"], "fetched": src.fetched, "requests": src.requests}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
