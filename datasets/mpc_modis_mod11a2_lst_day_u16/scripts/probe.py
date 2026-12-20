#!/usr/bin/env python3
"""Discovery probe for mpc_modis_mod11a2_lst_day_u16 (documentation; not run by build/verify).

1. For every candidate MODIS sinusoidal tile, one STAC POST /search on the
   collection modis-11A2-061 over the 2023 composites. Keep only ids with the
   'MOD11A2.' (Terra) prefix: Aqua 'MYD11A2.' items share the collection.
   Keep only the eight composite start days in COMPOSITE_DOYS.
2. For each kept item, range-read the LST_Day_1km COG header plus the single
   300x300 overview tile. Record:
   - the blob size and x-ms-blob-content-md5
   - the primary IFD structure: 1200x1200, uint16, Deflate, no predictor,
     512x512 tiles, nodata 0
   - the overview-estimated share of fill (0) pixels
   GDAL builds the overviews by averaging and skips nodata, so an overview
   pixel is 0 only when its whole 4x4 primary block is fill. The estimate
   therefore undercounts scattered cloud fill. build.sh measures the exact
   share and applies a looser fatal cap.
3. Write every candidate row to OUT.tsv (scripts/probe_candidates_2023.tsv).
4. `--select` mode turns that file into the pinned plan sources.tsv. It keeps
   every candidate with struct_ok = 1 and est_fill <= MAX_EST_FILL, where
   est_fill = ov_zero + QAPERCENTCLOUDCOVER/100 (overview fill, which is
   mostly ocean or sea, plus the header's cloud-cover percentage over land).
   On 12 fully decoded composites, est_fill matched the exact zero share
   within about 0.03.

Network I/O goes through curl, so the ~/.curlrc proxy configuration applies.

Usage: probe.py OUT.tsv [JOBS]
       probe.py --select CANDIDATES.tsv SOURCES.tsv
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import re
import struct
import subprocess
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS = "https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs"
COLLECTION = "modis-11A2-061"
ASSET = "LST_Day_1km"
YEAR = 2023
# Eight composites about 48 days apart (six 8-day periods), so every season is covered.
# Planetary Computer has no MOD11A2.A2023001 item (only MYD11A2.A2023001), so the
# winter slot uses the next composite, DOY 009.
COMPOSITE_DOYS = [9, 49, 97, 145, 193, 241, 289, 337]
# Land-dominant tiles across climate zones: Corn Belt and Great Plains, US desert
# Southwest, Chaco and Pampas, the Pannonian basin and Balkans, the Russian plain and
# Volga steppe, Sahel, Sahara, Sudan, Kazakhstan, Afghanistan, the Gangetic plain,
# Tibet, the Kalahari and inland Queensland. A first pass also probed h13v11, h18v04,
# h20v04, h27v05 and h29v12. Each carried 19-46% persistent fill (ocean or sea) in
# every season, so they were dropped as coastal.
TILES = [
    (9, 5), (10, 4), (10, 5), (11, 4), (12, 11), (12, 12),
    (19, 4), (20, 3), (21, 4),
    (18, 7), (19, 6), (21, 7), (22, 4), (24, 5), (25, 6), (26, 5),
    (20, 11), (30, 11),
]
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


def stac_items(h: int, v: int) -> list[dict]:
    body = json.dumps({
        "collections": [COLLECTION],
        "datetime": f"{YEAR}-01-01T00:00:00Z/{YEAR}-12-31T23:59:59Z",
        "query": {"modis:horizontal-tile": {"eq": h}, "modis:vertical-tile": {"eq": v}},
        "limit": 200,
    })
    feats = json.loads(curl(["-H", "Content-Type: application/json", "-X", "POST", "-d", body, STAC]))["features"]
    want = {f"A{YEAR}{doy:03d}" for doy in COMPOSITE_DOYS}
    # Terra only. The collection also returns stale duplicate items (a later
    # processing timestamp) whose LST_Day_1km href still points to the
    # original blob; keep the item whose id names the blob it serves.
    out = [f for f in feats if f["id"].startswith("MOD11A2.") and f["id"].split(".")[1] in want
           and f["assets"][ASSET]["href"].rsplit("/", 1)[1] == f"{f['id']}_{ASSET}.tif"]
    print(f"tile h{h:02d}v{v:02d}: stac={len(feats)} terra_selected={len(out)}", file=sys.stderr)
    return out


def probe_item(item: dict, query: str) -> dict[str, object]:
    props = item["properties"]
    h, v = props["modis:horizontal-tile"], props["modis:vertical-tile"]
    href = item["assets"][ASSET]["href"]
    head, headers = ranged(f"{href}?{query}", 0, 16383)
    total = int(headers["content-range"].rsplit("/", 1)[1])
    md5 = headers.get("x-ms-blob-content-md5", "")
    ifds = parse_ifds(head)
    p = ifds[0]
    struct_ok = (p[256] == [1200] and p[257] == [1200] and p[258] == [16] and p[259] == [8]
                 and p.get(317, [1]) == [1] and p[322] == [512] and p[323] == [512]
                 and p.get(339, [1]) == [1] and p.get(42113) == "0" and len(p[324]) == 9
                 and len(ifds) == 3)
    ov = ifds[-1]
    assert ov[256] == [300] and len(ov[324]) == 1
    raw, _ = ranged(f"{href}?{query}", ov[324][0], ov[324][0] + ov[325][0] - 1)
    px = struct.unpack("<" + "H" * (512 * 512), zlib.decompress(raw))
    vals = [px[r * 512 + c] for r in range(300) for c in range(300)]
    valid = [x for x in vals if x]
    meta = dict(re.findall(r'<Item name="([^"]+)"(?: [^>]*)?>([^<]*)</Item>', str(p.get(42112, ""))))
    cloud = int(meta["QAPERCENTCLOUDCOVER.1"])
    doy = int(item["id"].split(".")[1][5:8])
    start = dt.date(YEAR, 1, 1) + dt.timedelta(days=doy - 1)
    row = {
        "tile": f"h{h:02d}v{v:02d}", "doy": f"{doy:03d}", "item_id": item["id"],
        "start_date": start.isoformat(), "end_date": props["end_datetime"][:10],
        "size_bytes": total, "content_md5_hex": base64.b64decode(md5).hex() if md5 else "",
        "struct_ok": int(struct_ok),
        "ov_zero": round(1 - len(valid) / len(vals), 4),
        "qa_cloud_pct": cloud,
        # ocean/water fill seen in the overview plus header cloud cover over land:
        # tracked the exact fill share within ~0.03 on 12 fully decoded tiles.
        "est_fill": round(1 - len(valid) / len(vals) + cloud / 100, 4),
        "ov_valid_min": min(valid) if valid else "", "ov_valid_max": max(valid) if valid else "",
        "url": href,
    }
    print("\t".join(str(x) for x in row.values()), file=sys.stderr)
    return row


MAX_EST_FILL = 0.30
PLAN_KEYS = ["tile", "doy", "item_id", "start_date", "end_date", "size_bytes", "content_md5_hex",
             "ov_zero", "qa_cloud_pct", "est_fill", "url"]


def select(cand_path: str, out_path: str) -> None:
    import csv
    with open(cand_path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    keep = [r for r in rows if r["struct_ok"] == "1" and float(r["est_fill"]) <= MAX_EST_FILL]
    keep.sort(key=lambda r: (r["tile"], r["doy"]))
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\t".join(PLAN_KEYS) + "\n")
        for r in keep:
            fh.write("\t".join(r[k] for k in PLAN_KEYS) + "\n")
    print(f"candidates={len(rows)} selected={len(keep)} bytes={sum(int(r['size_bytes']) for r in keep)}",
          file=sys.stderr)


def main() -> None:
    if sys.argv[1] == "--select":
        select(sys.argv[2], sys.argv[3])
        return
    out_path = sys.argv[1]
    jobs = int(sys.argv[2]) if len(sys.argv) > 2 else 8
    with ThreadPoolExecutor(jobs) as pool:
        items = [f for group in pool.map(lambda t: stac_items(*t), TILES) for f in group]
    query = json.loads(curl([SAS]))["token"].lstrip("?")
    with ThreadPoolExecutor(jobs) as pool:
        rows = list(pool.map(lambda f: probe_item(f, query), items))
    rows.sort(key=lambda r: (r["tile"], r["doy"]))
    with open(out_path, "w", encoding="utf-8") as fh:
        keys = list(rows[0])
        fh.write("\t".join(keys) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[k]) for k in keys) + "\n")


if __name__ == "__main__":
    main()
