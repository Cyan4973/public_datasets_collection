#!/usr/bin/env python3
"""Remote layout probe (discover.sh only): central directory + IFD via curl range GETs.

For each region: parse the zip central directory from a 64 KB tail, then read
the stored GeoTIFF's IFD and tile tables through range GETs, run the recipe's
layout check (pinned spec when present), report the raw tag values the recipe
depends on (BitsPerSample, SampleFormat, Compression, Predictor, GDAL_NODATA),
count tiles that are not the all-nodata size, and decode the largest tile.
Network I/O is done by the curl CLI. Usage: probe_layout.py REGION...
"""
from __future__ import annotations

import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hydrodir as h  # noqa: E402

BASE_URL = "https://data.hydrosheds.org/file/hydrosheds-v1-dir"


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
            members.append((name, f[4], f[8], f[9], f[7], f[16]))  # name, method, csize, usize, crc, lho
            i += 46 + f[10] + f[11] + f[12]
        tif = [m for m in members if m[0] == h.tif_name(region)][0]
        lh = curl_range(url, tif[5], tif[5] + 29)
        fnl, exl = struct.unpack_from("<HH", lh, 26)
        base = tif[5] + 30 + fnl + exl
        rd = RemoteMember(url, base, tif[3])
        tags, _ = h.parse_ifd(rd, region)
        raw = {t: tags.get(t) for t in (h.T_BPS, h.T_SAMPLE_FORMAT, h.T_COMPRESSION, h.T_PREDICTOR,
                                         h.T_TILE_WIDTH, h.T_TILE_LENGTH, h.T_GDAL_NODATA)}
        spec = h.REGIONS.get(region)
        lay = h.read_layout(rd, region, spec)
        smallest = min(lay["counts"])
        land_tiles = sum(1 for c in lay["counts"] if c != smallest)
        k = max(range(len(lay["counts"])), key=lambda j: lay["counts"][j])
        tile = h.decode_tile(rd.read(lay["offsets"][k], lay["counts"][k]), lay)
        hist = {v: tile.count(bytes([v])) for v in sorted(set(tile))}
        print(f"{region} members={[(m[0], m[1], m[3], hex(m[4])) for m in members]} tif_base={base} "
              f"tags={raw} {lay['width']}x{lay['height']} origin=({lay['lon0']},{lay['lat0']}) "
              f"tiles={len(lay['counts'])} non_min_tiles={land_tiles} "
              f"probe_tile={k} hist={hist}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
