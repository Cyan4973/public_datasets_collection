#!/usr/bin/env python3
"""Discovery probe for mpc_modis_mod17a2hgf_gpp_8day_i16 (documentation; not run by build/verify).

1. STAC POST /search on collection modis-17A2HGF-061 for the two 2023 8-day
   composites used by the recipe: DOY 193 (2023-07-12..07-19, northern
   growing season) and DOY 017 (2023-01-17..01-24, southern growing season).
   Keep only IDs with the 'MOD17A2HGF.' (Terra) prefix -- Aqua 'MYD17A2HGF.'
   items share the collection and the platform property is empty.
2. Each tile is probed at exactly one date fixed by hemisphere *before*
   looking at data: vertical tile v <= 8 (north of ~10 S boundary, i.e. the
   northern half of the grid incl. the 0-10 N row) -> DOY 193, v >= 9 -> DOY 017.
3. For that item, range-read the Gpp_500m COG header (first 64 KiB) and the
   single-tile 300x300 overview IFD to record blob size,
   x-ms-blob-content-md5, primary IFD structure and overview estimates.

Overview pixels are GDAL averages of 8x8 primary blocks, so code pixels
(32761..32767) mixed with valid GPP become intermediate values. Valid 8-day
GPP on land stays far below 3000 (0.3 kg C/m^2/8 days), so the share of
overview pixels >= 3000 (ov_code_est) approximates the code share; the
median of overview pixels < 3000 (ov_valid_median) measures growing-season
activity. Both are used only for pre-download tile selection; build.sh and
verify.sh measure the real primary-grid statistics.
Network I/O goes through curl so ~/.curlrc proxy configuration applies.

Usage: probe.py OUT.tsv [JOBS]
"""
from __future__ import annotations

import base64
import json
import statistics
import struct
import subprocess
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS = "https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs"
COLLECTION = "modis-17A2HGF-061"
ASSET = "Gpp_500m"
DATES = {"193": "2023-07-12", "017": "2023-01-17"}
CODES = list(range(32761, 32768))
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


def probe_item(item: dict, doy: str, query: str) -> dict[str, object]:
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
                 and p.get(339, [1]) == [2] and p.get(42113) == "32767" and len(p[324]) == 25
                 and len(ifds) == 4)
    ov = ifds[-1]
    assert ov[256] == [300] and len(ov[324]) == 1
    raw, _ = ranged(f"{href}?{query}", ov[324][0], ov[324][0] + ov[325][0] - 1)
    px = struct.unpack("<" + "h" * (512 * 512), zlib.decompress(raw))
    vals = [px[r * 512 + c] for r in range(300) for c in range(300)]
    n = len(vals)
    valid = [x for x in vals if 0 <= x < 3000]
    row = {
        "tile": f"h{h:02d}v{v:02d}", "h": h, "v": v, "doy": doy, "item_id": item["id"], "href": href,
        "start_date": props["start_datetime"][:10], "end_date": props["end_datetime"][:10],
        "size": total, "md5_b64": md5, "md5_hex": base64.b64decode(md5).hex() if md5 else "",
        "struct_ok": int(struct_ok),
        **{f"ov_{c}": round(sum(1 for x in vals if x == c) / n, 4) for c in CODES},
        "ov_code_est": round(sum(1 for x in vals if x >= 3000) / n, 4),
        "ov_water_est": round(sum(1 for x in vals if x >= 32000) / n, 4),
        "ov_negative": round(sum(1 for x in vals if x < 0) / n, 4),
        "ov_zero": round(sum(1 for x in vals if x == 0) / n, 4),
        "ov_valid_median": statistics.median(valid) if valid else -1,
        "ov_valid_max": max(valid) if valid else -1,
        "ov_valid_distinct": len(set(valid)),
    }
    print("\t".join(str(x) for x in row.values()), file=sys.stderr)
    return row


def main() -> None:
    out_path = sys.argv[1]
    jobs = int(sys.argv[2]) if len(sys.argv) > 2 else 8
    jobs_list = []
    for doy, day in DATES.items():
        body = json.dumps({"collections": [COLLECTION],
                           "datetime": f"{day}T00:00:00Z/{day}T23:59:59Z", "limit": 1000})
        feats = json.loads(curl(["-H", "Content-Type: application/json", "-X", "POST", "-d", body, STAC]))["features"]
        terra = [f for f in feats if f["id"].startswith(f"MOD17A2HGF.A2023{doy}.")]
        print(f"stac doy={doy} items={len(feats)} terra={len(terra)}", file=sys.stderr)
        for f in terra:
            v = f["properties"]["modis:vertical-tile"]
            if (doy == "193") == (v <= 8):
                jobs_list.append((f, doy))
    jobs_list.sort(key=lambda fd: (fd[0]["properties"]["modis:horizontal-tile"], fd[0]["properties"]["modis:vertical-tile"]))
    query = json.loads(curl([SAS]))["token"].lstrip("?")
    with ThreadPoolExecutor(jobs) as pool:
        rows = list(pool.map(lambda fd: probe_item(fd[0], fd[1], query), jobs_list))
    with open(out_path, "w", encoding="utf-8") as fh:
        keys = list(rows[0])
        fh.write("\t".join(keys) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[k]) for k in keys) + "\n")


if __name__ == "__main__":
    main()
