#!/usr/bin/env python3
"""Discovery probe for mpc_modis_mod21a2_tes_emissivity_u8 (documentation; not run by build/verify).

For each requested 2023 8-day composite start DOY it runs ONE Planetary
Computer STAC search on collection modis-21A2-061 with platform=terra (all
~320 Terra MOD21A2 items of that composite fit in one page of limit 1000),
keeps the items whose ID starts with 'MOD21A2.A2023<DOY>.' for the candidate
tiles, and for each of the three emissivity assets (Emis_29, Emis_31,
Emis_32) range-reads the first 16 KiB of the COG with the anonymous SAS
signature. From that header it records: blob size (Content-Range),
x-ms-blob-content-md5, primary-IFD structure (1200x1200, uint8, Deflate,
Predictor 1, 512x512 tiles, nodata 0), and the embedded HDF-EOS QA
percentages. QAPERCENTMISSINGDATA.1 matches the real DN-0 fill fraction
(checked on h08v05 DOY 185: header 22 %, decoded grid 21 %), so it is the
screening statistic; build.sh and verify.sh measure the real grids.

Network I/O goes through curl (subprocess) so the proxy settings in
~/.curlrc apply.

Usage: probe.py OUT.tsv DOY[,DOY...] h20v06 h08v05 ...
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import re
import struct
import subprocess
import sys

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS = "https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs"
COLLECTION = "modis-21A2-061"
BANDS = ("Emis_29", "Emis_31", "Emis_32")
YEAR = 2023
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 8: 2, 9: 4, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}
QA_KEYS = ("QAPERCENTMISSINGDATA.1", "QAPERCENTGOODQUALITY", "QAPERCENTOTHERQUALITY",
           "QAPERCENTNOTPRODUCEDCLOUD", "QAPERCENTNOTPRODUCEDOTHER")


def curl(args: list[str]) -> bytes:
    return subprocess.run(["curl", "-fsSL", "--retry", "6", "--retry-all-errors", "--retry-delay", "3",
                           "--max-time", "180", *args], check=True, capture_output=True).stdout


def ranged(url: str, start: int, end: int) -> tuple[bytes, dict[str, str]]:
    proc = subprocess.run(["curl", "-fsS", "--retry", "6", "--retry-all-errors", "--retry-delay", "3",
                           "--max-time", "120", "-r", f"{start}-{end}", "-D", "/dev/stderr", "-o", "-", url],
                          check=True, capture_output=True)
    headers: dict[str, str] = {}
    for line in proc.stderr.decode("latin-1").split("\r\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return proc.stdout, headers


def ifd0(data: bytes) -> dict[int, object]:
    assert data[:4] == b"II*\x00", "expected little-endian classic TIFF"
    off = struct.unpack_from("<I", data, 4)[0]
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
            tags[tag] = raw.rstrip(b"\0").decode("latin-1")
        elif ft in TYPE_FMT:
            tags[tag] = list(struct.unpack("<" + TYPE_FMT[ft] * cnt, raw))
    return tags


def main() -> None:
    out_path, doys, tiles = sys.argv[1], [int(x) for x in sys.argv[2].split(",")], sys.argv[3:]
    query = json.loads(curl([SAS]))["token"].lstrip("?")
    rows = []
    for doy in doys:
        day = (dt.date(YEAR, 1, 1) + dt.timedelta(days=doy - 1)).isoformat()
        body = json.dumps({"collections": [COLLECTION], "datetime": f"{day}T00:00:00Z/{day}T23:59:59Z",
                           "query": {"platform": {"eq": "terra"}}, "limit": 1000})
        feats = json.loads(curl(["-H", "Content-Type: application/json", "-X", "POST", "-d", body, STAC]))["features"]
        by_tile: dict[str, list[dict]] = {}
        for f in feats:
            m = re.fullmatch(rf"MOD21A2\.A{YEAR}{doy:03d}\.(h\d\dv\d\d)\.061\.\d{{13}}", f["id"])
            if m:
                by_tile.setdefault(m.group(1), []).append(f)
        print(f"doy={doy:03d} terra_items={len(feats)} tiles={len(by_tile)}", file=sys.stderr)
        for tile in tiles:
            hits = by_tile.get(tile, [])
            if len(hits) != 1:
                print(f"{tile} doy={doy:03d}: {len(hits)} Terra items", file=sys.stderr)
                continue
            item = hits[0]
            row: dict[str, object] = {
                "tile": tile, "doy": f"{doy:03d}", "item_id": item["id"],
                "start_datetime": item["properties"].get("start_datetime", ""),
                "end_datetime": item["properties"].get("end_datetime", ""),
            }
            for band in BANDS:
                href = item["assets"][band]["href"]
                head, headers = ranged(f"{href}?{query}", 0, 16383)
                total = int(headers["content-range"].rsplit("/", 1)[1])
                md5 = headers.get("x-ms-blob-content-md5", "")
                p = ifd0(head)
                struct_ok = (p[256] == [1200] and p[257] == [1200] and p[258] == [8] and p[259] == [8]
                             and p.get(317, [1]) == [1] and p[322] == [512] and p[323] == [512]
                             and p.get(339, [1]) == [1] and str(p.get(42113, "")).strip() == "0"
                             and len(p[324]) == 9)
                meta = str(p.get(42112, ""))
                items = dict(re.findall(r'<Item name="([^"]+)">([^<]*)</Item>', meta))
                tag = band[-2:]
                row[f"href_{tag}"] = href
                row[f"size_{tag}"] = total
                row[f"md5_{tag}"] = base64.b64decode(md5).hex() if md5 else ""
                row[f"struct_ok_{tag}"] = int(struct_ok and items.get("add_offset") == "0.49"
                                              and items.get("scale_factor") == "0.002"
                                              and items.get("_FillValue") == "0")
                if band == "Emis_29":
                    for k in QA_KEYS:
                        row[k.split(".")[0].replace("QAPERCENT", "qa_").lower()] = items.get(k, "")
            rows.append(row)
            print(f"{tile} {doy:03d} missing={row['qa_missingdata']} good={row['qa_goodquality']} "
                  f"sizes={row['size_29']},{row['size_31']},{row['size_32']} ok={row['struct_ok_29']}"
                  f"{row['struct_ok_31']}{row['struct_ok_32']}", file=sys.stderr)
    with open(out_path, "w", encoding="utf-8") as fh:
        keys = list(rows[0])
        fh.write("\t".join(keys) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[k]) for k in keys) + "\n")


if __name__ == "__main__":
    main()
