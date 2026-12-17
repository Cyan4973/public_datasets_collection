#!/usr/bin/env python3
"""Discovery-only probe: decode one remote granule's dt_analysis via HTTP
range requests (curl, 64 KiB pages, about 3 MB per granule) and print its
fill fraction.  Used by discover.sh to pin sources.tsv; never by
download/build/verify.

usage: probe_ranges.py URL SIZE FILENAME
"""
from __future__ import annotations

import struct as _struct
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import acspo_dt  # noqa: E402
import h5lite  # noqa: E402

PAGE = 1 << 16


class RemoteBuffer:
    """Read-only, page-cached view over a remote file (bytes-like subset)."""

    def __init__(self, url: str, size: int):
        self.url, self.size, self.pages, self.fetched = url, size, {}, 0

    def __len__(self) -> int:
        return self.size

    def _page(self, p: int) -> bytes:
        if p not in self.pages:
            a = p * PAGE
            b = min(self.size, a + PAGE) - 1
            for _attempt in range(5):
                res = subprocess.run(["curl", "-fsS", "--max-time", "60", "--retry", "3", "-r", f"{a}-{b}", self.url],
                                     capture_output=True)
                if res.returncode == 0 and len(res.stdout) == b - a + 1:
                    break
            else:
                raise SystemExit(f"range {a}-{b} failed for {self.url}")
            self.pages[p] = res.stdout
            self.fetched += len(res.stdout)
        return self.pages[p]

    def read(self, a: int, b: int) -> bytes:
        b = min(b, self.size)
        if b <= a:
            return b""
        out = bytearray()
        for p in range(a // PAGE, (b - 1) // PAGE + 1):
            page = self._page(p)
            out += page[max(a, p * PAGE) - p * PAGE:min(b, (p + 1) * PAGE) - p * PAGE]
        return bytes(out)

    def __getitem__(self, key):
        if isinstance(key, slice):
            return self.read(key.start or 0, self.size if key.stop is None else key.stop)
        return self.read(key, key + 1)[0]


class _StructShim:
    def __getattr__(self, name):
        return getattr(_struct, name)

    @staticmethod
    def unpack_from(fmt, buf, offset=0):
        if isinstance(buf, RemoteBuffer):
            return _struct.unpack_from(fmt, buf.read(offset, offset + _struct.calcsize(fmt)), 0)
        return _struct.unpack_from(fmt, buf, offset)


def main() -> None:
    url, size, filename = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    h5lite.struct = _StructShim()
    acspo_dt.struct = _StructShim()
    raw = RemoteBuffer(url, size)
    grid, meta = acspo_dt.decode(raw, filename, "name")
    stats = acspo_dt.profile(grid)
    print(f"{stats['fill_fraction']:.4f}\tvalid={stats['valid_count']}\trange={stats['valid_min']}..{stats['valid_max']}"
          f"\tmode={stats['valid_mode']}\tstart={meta['start_time']}\ttime={meta['time_seconds_since_1981']}"
          f"\tchunk_bytes={meta['chunk_stored_bytes']}\tmasks={meta['chunk_filter_masks']}\tfetched={raw.fetched}")


if __name__ == "__main__":
    main()
