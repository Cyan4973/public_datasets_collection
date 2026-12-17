#!/usr/bin/env python3
"""Discovery probe for mpc_modis_mod10a2_eight_day_snow_chronology_u8.

This script records how scripts/probe_candidates.tsv (and from it
sources.tsv) was resolved. build.sh and verify.sh never run it.

For each fixed 8-day period start, the probe runs one STAC /search on
collection modis-10A2-061 for every tile in MODIS sinusoidal rows v02-v04
(about 40-70 N). All such tiles fit on one result page. It keeps only Terra
items: the ID must start with 'MOD10A2.A<YYYYDDD>.', the STAC platform must
be 'terra' or absent (absent on every 2024-04-06 item), the start_datetime
must equal the period start, and the embedded
ASSOCIATEDPLATFORMSHORTNAME.1 must read 'Terra'. Aqua MYD10A2
items match the same query and overlapping periods can match the datetime
filter, so both are dropped. For each kept item, a single range request for
the first 16 KiB of its Eight_Day_Snow_Cover COG returns:

  * the blob size (from Content-Range) and the Azure x-ms-blob-content-md5;
  * the primary-IFD structure;
  * the embedded HDF-EOS metadata: SNOWCOVERPERCENT (percent of land cells
    the PGE maps as snow in Maximum_Snow_Extent, computed on the full grid),
    QAPERCENTCLOUDCOVER.1, Number of input days, PRODUCTIONDATETIME.

  * the zero fraction of the single-tile 300x300 overview (about 20-90 KB
    more per item).

The COG overview pyramid is average-resampled. That invents bit
combinations and underestimates the zero fraction: one tile showed 0.015 in
the overview against 0.150 at full resolution. The overview zero fraction
is therefore used only as a necessary condition (a lower bound of the true
zero fraction). The definitive rule is evaluated by build.sh on the
full-resolution grid.

Network I/O goes through curl (subprocess), so the ~/.curlrc proxy applies.

Usage: probe.py OUT_CANDIDATES.tsv
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import datetime as dt
import json
import re
import struct
import subprocess
import sys
import threading
import time
import zlib

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS = "https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs"
COLLECTION = "modis-10A2-061"
ASSET = "Eight_Day_Snow_Cover"
ROWS = (2, 4)
# Every fourth MOD10A2 period (32 days apart) from 2023-11-01 to 2024-04-06,
# which covers the 2023/24 Northern-Hemisphere snow season.
PERIOD_STARTS = ["2023-11-01", "2023-12-03", "2024-01-01", "2024-02-02", "2024-03-05", "2024-04-06"]
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}

_sas_lock = threading.Lock()
_sas = {"token": "", "at": 0.0}


def curl(args: list[str]) -> bytes:
    return subprocess.run(["curl", "-fsSL", "--retry", "6", "--retry-all-errors", "--retry-delay", "3",
                           "--max-time", "120", *args], check=True, capture_output=True).stdout


def sas_token() -> str:
    with _sas_lock:
        if _sas["token"] and time.time() - _sas["at"] < 1200:
            return _sas["token"]
        for attempt in range(8):
            try:
                token = str(json.loads(curl([SAS]))["token"]).lstrip("?")
                if token:
                    _sas.update(token=token, at=time.time())
                    return token
            except (subprocess.CalledProcessError, ValueError, KeyError):
                pass
            time.sleep(2 * 2 ** attempt)
        raise SystemExit("could not obtain a SAS token")


def ranged(url: str, start: int, end: int) -> tuple[bytes, dict[str, str]]:
    proc = subprocess.run(["curl", "-fsS", "--retry", "6", "--retry-all-errors", "--retry-delay", "3",
                           "--max-time", "120", "-r", f"{start}-{end}", "-D", "/dev/stderr", "-o", "-",
                           f"{url}?{sas_token()}"], check=True, capture_output=True)
    headers: dict[str, str] = {}
    for line in proc.stderr.decode("latin-1").split("\r\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return proc.stdout, headers


def parse_ifds(data: bytes) -> list[dict[int, object]]:
    assert data[:4] == b"II*\x00", "expected little-endian classic TIFF"
    off = struct.unpack_from("<I", data, 4)[0]
    ifds = []
    while off:
        ifds.append(parse_ifd(data, off))
        n = struct.unpack_from("<H", data, off)[0]
        off = struct.unpack_from("<I", data, off + 2 + 12 * n)[0]
    return ifds


def parse_ifd(data: bytes, off: int) -> dict[int, object]:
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


def doy_of(day: str) -> int:
    return dt.date.fromisoformat(day).timetuple().tm_yday


def search(day: str) -> list[dict]:
    body = json.dumps({
        "collections": [COLLECTION],
        "datetime": f"{day}T00:00:00Z/{day}T23:59:59Z",
        "query": {"modis:vertical-tile": {"gte": ROWS[0], "lte": ROWS[1]}},
        "limit": 1000,
    })
    page = json.loads(curl(["-H", "Content-Type: application/json", "-X", "POST", "-d", body, STAC]))
    if any(link.get("rel") == "next" for link in page.get("links", [])):
        raise SystemExit(f"{day}: STAC result is paged; extend the probe")
    prefix = f"MOD10A2.A{day[:4]}{doy_of(day):03d}."
    # Some items (e.g. every 2024-04-06 item) lack the STAC 'platform'
    # property; the MOD10A2 ID prefix plus the embedded
    # ASSOCIATEDPLATFORMSHORTNAME.1 = Terra check in probe_item() decide.
    items = [f for f in page["features"]
             if f["id"].startswith(prefix) and f["properties"].get("platform") in ("terra", None)
             and f["properties"].get("start_datetime", "").startswith(day)]
    tiles = [f["id"].split(".")[2] for f in items]
    if len(tiles) != len(set(tiles)):
        raise SystemExit(f"{day}: more than one Terra item for a tile")
    return items


def probe_item(day: str, item: dict) -> dict[str, object]:
    href = item["assets"][ASSET]["href"]
    head, headers = ranged(href, 0, 16383)
    total = int(headers["content-range"].rsplit("/", 1)[1])
    md5 = headers.get("x-ms-blob-content-md5", "")
    ifds = parse_ifds(head)
    p = ifds[0]
    struct_ok = (p[256] == [2400] and p[257] == [2400] and p[258] == [8] and p[259] == [8]
                 and p.get(317, [1]) == [1] and p[322] == [512] and p[323] == [512]
                 and p.get(339, [1]) == [1] and p.get(42113) == "0" and len(p[324]) == 25
                 and [i[256] for i in ifds[1:]] == [[1200], [600], [300]])
    meta = str(p.get(42112, ""))

    def item_meta(name: str) -> str:
        m = re.search(rf'<Item name="{re.escape(name)}"[^>]*>([^<]*)</Item>', meta)
        return m.group(1) if m else ""

    tile = item["id"].split(".")[2]
    doy = doy_of(day)
    end = item["properties"].get("end_datetime", "")[:10]
    expected = {
        "SHORTNAME": "MOD10A2", "VERSIONID": "61", "ASSOCIATEDPLATFORMSHORTNAME.1": "Terra",
        "LOCALGRANULEID": f"{item['id']}.hdf", "HORIZONTALTILENUMBER": str(int(tile[1:3])),
        "VERTICALTILENUMBER": str(int(tile[4:6])), "RANGEBEGINNINGDATE": day, "RANGEENDINGDATE": end,
        "long_name": "Eight day snow cover chronobyte", "_FillValue": "0", "valid_range": "0, 255",
        "units": "bit", "identifier_product_doi": "10.5067/MODIS/MOD10A2.061",
        "DATACOLUMNS": "2400", "DATAROWS": "2400",
    }
    wrong = {k: item_meta(k) for k, v in expected.items() if item_meta(k) != v}

    # 300x300 overview (one 512x512 tile). Its zero fraction is a LOWER bound
    # of the full-resolution zero fraction: averaging a block that holds any
    # nonzero value yields nonzero, while an all-zero block stays zero. The
    # bound fails only when a block averages to < 0.5, which is rare in
    # practice (the 12-tile calibration confirmed it).
    ov = ifds[-1]
    assert ov[256] == [300] and len(ov[324]) == 1, "unexpected smallest overview"
    ov_off, ov_len = ov[324][0], ov[325][0]
    if ov_off + ov_len <= len(head):
        raw = head[ov_off:ov_off + ov_len]
    else:
        raw, _ = ranged(href, ov_off, ov_off + ov_len - 1)
    px = zlib.decompress(raw)
    zeros = sum(px[r * 512:r * 512 + 300].count(0) for r in range(300))
    return {
        "period_start": day, "period_end": end, "doy": f"{doy:03d}", "tile": tile, "item_id": item["id"],
        "platform": item["properties"].get("platform") or "-", "href": href, "size_bytes": total,
        "md5_hex": base64.b64decode(md5).hex() if md5 else "",
        "struct_ok": int(struct_ok), "meta_ok": int(not wrong),
        "meta_mismatch": ";".join(f"{k}={v}" for k, v in sorted(wrong.items())) or "-",
        "input_days": item_meta("Number of input days"),
        "production_datetime": item_meta("PRODUCTIONDATETIME"),
        "hdr_snowcoverpercent": item_meta("SNOWCOVERPERCENT"),
        "hdr_cloudpercent": item_meta("QAPERCENTCLOUDCOVER.1"),
        "hdr_missingpercent": item_meta("QAPERCENTMISSINGDATA.1"),
        "ov_zero_fraction": round(zeros / 90000, 4),
    }


def main() -> None:
    out_path = sys.argv[1]
    jobs = []
    for day in PERIOD_STARTS:
        items = search(day)
        print(f"{day}: {len(items)} Terra items in rows v{ROWS[0]:02d}-v{ROWS[1]:02d}", file=sys.stderr)
        jobs.extend((day, item) for item in items)
    sas_token()
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(lambda job: probe_item(*job), jobs))
    rows.sort(key=lambda r: (r["period_start"], r["tile"]))
    keys = list(rows[0])
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\t".join(keys) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[k]) for k in keys) + "\n")
    print(f"wrote {len(rows)} candidate rows to {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
