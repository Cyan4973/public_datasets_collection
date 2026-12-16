#!/usr/bin/env python3
"""Discovery probe for mpc_modis_mod16a3gf_annual_et_u16 (documentation; not run by build/verify).

1. STAC POST /search on collection modis-16A3GF-061 for the 2022 annual
   composite (start 2022-01-01); keep only IDs with the 'MOD16A3GF.' (Terra)
   prefix -- Aqua 'MYD16A3GF.' items share the collection and the platform
   property is empty.
2. For every Terra tile, range-read the ET_500m COG header (first 64 KiB) and
   the single-tile 300x300 overview IFD to record blob size,
   x-ms-blob-content-md5, primary IFD structure, and overview-estimated
   shares of the native codes 65529..65535.

Overview pixels are GDAL *averages* of 8x8 primary blocks, so exact code
matches undercount codes near coasts and desert edges; the ov_ge30000 column
(share of overview pixels >= 30000, i.e. > 3000 mm/yr, which no land ET
reaches) is the better total-code estimate. Both are used only for
pre-download tile selection; build.sh measures the real shares.
Network I/O goes through curl so ~/.curlrc proxy configuration applies.

Usage: probe.py OUT.tsv [JOBS]
"""
from __future__ import annotations

import base64
import json
import struct
import subprocess
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS = "https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs"
COLLECTION = "modis-16A3GF-061"
ASSET = "ET_500m"
CODES = list(range(65529, 65536))
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 8: "h", 9: "i", 12: "d", 16: "Q"}


def curl(args: list[str]) -> bytes:
    return subprocess.run(["curl", "-fsSL", "--retry", "6", "--retry-all-errors", "--retry-delay", "3",
                           "--max-time", "120", *args], check=True, capture_output=True).stdout


def ranged(url: str, start: int, end: int) -> tuple[bytes, dict[str, str]]:
    out = subprocess.run(["curl", "-fsS", "--retry", "6", "--retry-all-errors", "--retry-delay", "3",
                          "--max-time", "120", "-r", f"{start}-{end}", "-D", "-", "-o", "/dev/stdout", url],
                         check=True, capture_output=True).stdout
    pos = out.find(b"HTTP/1.1 206")
    split = out.find(b"\r\n\r\n", pos) + 4
    head, body = out[pos:split].decode("latin1"), out[split:]
    headers = {}
    for line in head.split("\r\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return body, headers


def parse_ifds(data: bytes) -> list[dict[int, object]]:
    assert data[:4] == b"II*\x00", "expected little-endian classic TIFF"
    off = struct.unpack_from("<I", data, 4)[0]
    ifds = []
    while off:
        n = struct.unpack_from("<H", data, off)[0]
        tags: dict[int, object] = {}
        for i in range(n):
            p = off + 2 + 12 * i
            tag, ft, cnt = struct.unpack_from("<HHI", data, p)
            size = TYPE_SIZE[ft] * cnt
            if size <= 4:
                raw = data[p + 8:p + 8 + size]
            else:
                vo = struct.unpack_from("<I", data, p + 8)[0]
                raw = data[vo:vo + size]
                assert len(raw) == size, "IFD value outside probed header range"
            if ft == 2:
                tags[tag] = raw.rstrip(b"\0").decode("latin1")
            elif ft in TYPE_FMT:
                tags[tag] = list(struct.unpack("<" + TYPE_FMT[ft] * cnt, raw))
        ifds.append(tags)
        off = struct.unpack_from("<I", data, off + 2 + 12 * n)[0]
    return ifds


def probe_item(item: dict, query: str) -> dict[str, object]:
    props = item["properties"]
    h, v = props["modis:horizontal-tile"], props["modis:vertical-tile"]
    href = item["assets"][ASSET]["href"]
    head, headers = ranged(f"{href}?{query}", 0, 65535)
    total = int(headers["content-range"].rsplit("/", 1)[1])
    md5 = headers.get("x-ms-blob-content-md5", "")
    ifds = parse_ifds(head)
    p = ifds[0]
    struct_ok = (p[256] == [2400] and p[257] == [2400] and p[258] == [16] and p[259] == [8]
                 and p.get(317, [1]) == [1] and p[322] == [512] and p[323] == [512]
                 and p.get(339, [1]) == [1] and p.get(42113) == "65535" and len(p[324]) == 25
                 and len(ifds) == 4)
    ov = ifds[-1]
    assert ov[256] == [300] and len(ov[324]) == 1
    raw, _ = ranged(f"{href}?{query}", ov[324][0], ov[324][0] + ov[325][0] - 1)
    px = struct.unpack("<" + "H" * (512 * 512), zlib.decompress(raw))
    vals = [px[r * 512 + c] for r in range(300) for c in range(300)]
    n = len(vals)
    shares = {c: sum(1 for x in vals if x == c) / n for c in CODES}
    valid = [x for x in vals if x <= 65500]
    row = {
        "tile": f"h{h:02d}v{v:02d}", "h": h, "v": v, "item_id": item["id"], "href": href,
        "size": total, "md5_b64": md5, "md5_hex": base64.b64decode(md5).hex() if md5 else "",
        "struct_ok": int(struct_ok),
        **{f"ov_{c}": round(shares[c], 4) for c in CODES},
        "ov_code_share": round(sum(shares.values()), 4),
        # The overviews are averaged, so coastal/desert-edge blocks become
        # intermediate non-physical values; >= 30000 (3000 mm/yr) approximates
        # the true code share better than exact code matches.
        "ov_ge30000": round(sum(1 for x in vals if x >= 30000) / n, 4),
        "ov_other_invalid": round(sum(1 for x in vals if 65500 < x < 65529) / n, 4),
        "ov_valid_min": min(valid) if valid else "", "ov_valid_max": max(valid) if valid else "",
        "ov_valid_distinct": len(set(valid)),
    }
    print("\t".join(str(x) for x in row.values()), file=sys.stderr)
    return row


def main() -> None:
    out_path = sys.argv[1]
    jobs = int(sys.argv[2]) if len(sys.argv) > 2 else 6
    body = json.dumps({"collections": [COLLECTION],
                       "datetime": "2022-01-01T00:00:00Z/2022-01-01T23:59:59Z", "limit": 1000})
    feats = json.loads(curl(["-H", "Content-Type: application/json", "-X", "POST", "-d", body, STAC]))["features"]
    terra = sorted((f for f in feats if f["id"].startswith("MOD16A3GF.A2022001.")),
                   key=lambda f: (f["properties"]["modis:horizontal-tile"], f["properties"]["modis:vertical-tile"]))
    print(f"stac items={len(feats)} terra={len(terra)}", file=sys.stderr)
    query = json.loads(curl([SAS]))["token"].lstrip("?")
    with ThreadPoolExecutor(jobs) as pool:
        rows = list(pool.map(lambda f: probe_item(f, query), terra))
    with open(out_path, "w", encoding="utf-8") as fh:
        keys = list(rows[0])
        fh.write("\t".join(keys) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[k]) for k in keys) + "\n")


if __name__ == "__main__":
    main()
