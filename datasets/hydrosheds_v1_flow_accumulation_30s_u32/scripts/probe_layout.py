#!/usr/bin/env python3
"""Remote layout probe (discover.sh only): central directory + IFD via curl range GETs.

For each region: parse the zip central directory from a 64 KB tail, then read
the stored GeoTIFF's IFD and tile tables through range GETs, run the recipe's
pinned layout check, count all-nodata tiles (an upper bound on valid cells)
and decode the largest tile. Network I/O is done by the curl CLI.
"""
from __future__ import annotations

import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hydroacc as h  # noqa: E402

BASE_URL = "https://data.hydrosheds.org/file/hydrosheds-v1-acc"


def curl_range(url: str, start: int, end: int | None) -> bytes:
    spec = f"-{-start}" if end is None else f"{start}-{end}"
    return subprocess.run(["curl", "-sfL", "--max-time", "60", "-r", spec, url],
                          capture_output=True, check=True).stdout


class RemoteMember:
    def __init__(self, url: str, base: int, size: int):
        self.url, self.base, self.size = url, base, size

    def read(self, off: int, n: int) -> bytes:
        b = curl_range(self.url, self.base + off, self.base + off + n - 1)
        if len(b) != n:
            raise ValueError("short range read")
        return b


def main() -> int:
    for region in sys.argv[1:]:
        url = f"{BASE_URL}/{h.zip_name(region)}"
        tail = curl_range(url, -65536, None)
        e = tail.rfind(b"PK\x05\x06")
        _s, _a, _b, _c, n, cd_size, _cd_off, _cl = struct.unpack_from("<IHHHHIIH", tail, e)
        i = e - cd_size
        members = []
        for _ in range(n):
            f = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, i)
            name = tail[i + 46 : i + 46 + f[10]].decode()
            members.append((name, f[4], f[8], f[9], f[7], f[16]))
            i += 46 + f[10] + f[11] + f[12]
        tif = [m for m in members if m[0] == h.tif_name(region)][0]
        base = tif[5] + 30 + len(tif[0])  # local header has no extra field in these zips
        rd = RemoteMember(url, base, tif[3])
        spec = h.REGIONS.get(region)
        lay = h.read_layout(rd, region, spec)
        land_tiles = sum(1 for c in lay["counts"] if c != min(lay["counts"]))
        k = max(range(len(lay["counts"])), key=lambda j: lay["counts"][j])
        vals = [v for v in h.decode_tile(rd.read(lay["offsets"][k], lay["counts"][k]), lay) if v != h.NODATA]
        print(f"{region} members={[(m[0], m[1], m[3], hex(m[4])) for m in members]} "
              f"{lay['width']}x{lay['height']} tiles={len(lay['counts'])} non_empty_tiles={land_tiles} "
              f"upper_bound_valid={land_tiles * lay['tile_w'] * lay['tile_h']} "
              f"probe_tile={k} min={min(vals)} max={max(vals)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
