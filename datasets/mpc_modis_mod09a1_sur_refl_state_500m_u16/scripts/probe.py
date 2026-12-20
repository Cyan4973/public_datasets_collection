#!/usr/bin/env python3
"""Discovery probe for mpc_modis_mod09a1_sur_refl_state_500m_u16.

Documentation only: build.sh and verify.sh never run it. It records how
sources.tsv was resolved.

1. For each candidate MODIS sinusoidal tile, one STAC POST /search on the
   collection modis-09A1-061 over 2023. Keep only ids with the 'MOD09A1.'
   (Terra) prefix, because Aqua 'MYD09A1.' items share the collection. Keep
   only the composite start days in COMPOSITE_DOYS, and only items whose
   sur_refl_state_500m href names the item id (this guards against stale
   duplicate items).
2. For each kept item, range-read the COG header (IFDs plus GDAL metadata) and
   the single tile of the 300x300 overview. Record:
   - blob size and x-ms-blob-content-md5
   - primary IFD structure
   - the granule's PERCENTLAND, PERCENTCLOUDY and QAPERCENTMISSINGDATA
   - fill share and modal-value share of the 300x300 overview (recorded only:
     GDAL averaged the bitfield into overviews, so it underestimates the
     modal share by a factor of about 1.5-1.8)
   - fill share and modal-value share of five full interior primary tiles
     (indices 6, 8, 12, 16, 18 of the 5x5 tile grid, 1,310,720 exact
     pixels), which is the selection estimator
3. Write all candidate rows to OUT.tsv (scripts/probe_candidates_2023.tsv).
4. `--select` turns the candidates into the pinned plan sources.tsv (rules in
   select()).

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
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS = "https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs"
COLLECTION = "modis-09A1-061"
ASSET = "sur_refl_state_500m"
YEAR = 2023
COMPOSITE_DOYS = [17, 113, 209, 289]
# Land-dominant tiles on six continents (the same pool as the accepted
# mpc_modis_mod13a1_ndvi_i16 recipe).
TILES = [
    (9, 5), (10, 4), (10, 5), (11, 3), (11, 4), (11, 9), (12, 10), (12, 11), (13, 10),
    (18, 7), (19, 4), (19, 8), (20, 3), (20, 9), (20, 11), (21, 5), (21, 8),
    (23, 5), (25, 4), (25, 5), (25, 6), (27, 6), (29, 11), (30, 11),
]
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 8: "h", 9: "i", 12: "d", 16: "Q"}
FILL = 65535
PRIMARY_SAMPLE_TILES = (6, 8, 12, 16, 18)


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
    out = [f for f in feats if f["id"].startswith("MOD09A1.") and f["id"].split(".")[1] in want
           and f["properties"].get("platform") == "terra"
           and f["assets"][ASSET]["href"].rsplit("/", 1)[1] == f"{f['id']}_{ASSET}.tif"]
    print(f"tile h{h:02d}v{v:02d}: stac={len(feats)} terra_selected={len(out)}", file=sys.stderr)
    return out


def probe_item(item: dict, query: str) -> dict[str, object]:
    props = item["properties"]
    h, v = props["modis:horizontal-tile"], props["modis:vertical-tile"]
    href = item["assets"][ASSET]["href"]
    head, headers = ranged(f"{href}?{query}", 0, 32767)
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
    hist = Counter(vals)
    mode_val, mode_n = hist.most_common(1)[0]
    # Exact sample of the primary grid: five full interior 512x512 tiles
    # (row-major tile indices 6, 8, 12, 16, 18 of the 5x5 tile grid).
    pt_hist: Counter[int] = Counter()
    for t in PRIMARY_SAMPLE_TILES:
        off, n = p[324][t], p[325][t]
        raw, _ = ranged(f"{href}?{query}", off, off + n - 1)
        pt_hist.update(struct.unpack("<" + "H" * (512 * 512), zlib.decompress(raw)))
    pt_total = sum(pt_hist.values())
    pt_mode_val, pt_mode_n = pt_hist.most_common(1)[0]
    meta = dict(re.findall(r'<Item name="([^"]+)"(?: [^>]*)?>([^<]*)</Item>', str(p.get(42112, ""))))
    doy = int(item["id"].split(".")[1][5:8])
    start = dt.date(YEAR, 1, 1) + dt.timedelta(days=doy - 1)
    row = {
        "tile": f"h{h:02d}v{v:02d}", "doy": f"{doy:03d}", "item_id": item["id"],
        "start_date": start.isoformat(), "end_date": props["end_datetime"][:10],
        "size_bytes": total, "content_md5_hex": base64.b64decode(md5).hex() if md5 else "",
        "struct_ok": int(struct_ok),
        "pct_land": int(meta["PERCENTLAND"]),
        "pct_cloudy": int(meta["PERCENTCLOUDY"]),
        "pct_missing": int(meta["QAPERCENTMISSINGDATA.1"]),
        "ov_fill": round(hist.get(FILL, 0) / len(vals), 4),
        "ov_mode_value": mode_val,
        "ov_mode_frac": round(mode_n / len(vals), 4),
        "ov_distinct": len(hist),
        "pt_fill": round(pt_hist.get(FILL, 0) / pt_total, 4),
        "pt_mode_value": pt_mode_val,
        "pt_mode_frac": round(pt_mode_n / pt_total, 4),
        "pt_distinct": len(pt_hist),
        "url": href,
    }
    print("\t".join(str(x) for x in row.values()), file=sys.stderr)
    return row


# Selection (per candidate, no tile-level coupling): keep a tile-composite when
# struct_ok, PERCENTLAND >= MIN_LAND, QAPERCENTMISSINGDATA <= MAX_MISSING,
# overview fill share <= MAX_OV_FILL, and modal-value share of the five
# sampled primary tiles <= MAX_PT_MODE. On nine fully decoded candidates the
# primary-tile estimate was within -0.005..+0.14 of the exact grid's modal share
# (it usually overestimates, since interior tiles hold less coast and water). So
# 0.70 keeps every selected grid well clear of the 0.80 single-value cap that
# build/verify enforce exactly. The rule drops clear-sky arid or
# semi-arid composites, where the clear-land low-aerosol word 72 covers most of
# the tile. The overview modal share (ov_mode_frac) is recorded but not used:
# GDAL averaged the bitfield, so it underestimates by about 1.5-1.8x.
MIN_LAND = 75
MAX_MISSING = 5
MAX_OV_FILL = 0.05
MAX_PT_MODE = 0.70
PLAN_KEYS = ["tile", "doy", "item_id", "start_date", "end_date", "size_bytes", "content_md5_hex",
             "pct_land", "pct_cloudy", "pt_mode_value", "pt_mode_frac", "url"]


def select(cand_path: str, out_path: str) -> None:
    import csv
    with open(cand_path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    keep = [r for r in rows if r["struct_ok"] == "1" and int(r["pct_land"]) >= MIN_LAND
            and int(r["pct_missing"]) <= MAX_MISSING and float(r["ov_fill"]) <= MAX_OV_FILL
            and float(r["pt_mode_frac"]) <= MAX_PT_MODE]
    keep.sort(key=lambda r: (r["tile"], r["doy"]))
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\t".join(PLAN_KEYS) + "\n")
        for r in keep:
            fh.write("\t".join(r[k] for k in PLAN_KEYS) + "\n")
    print(f"candidates={len(rows)} tiles={len({r['tile'] for r in keep})} selected={len(keep)} "
          f"bytes={sum(int(r['size_bytes']) for r in keep)}", file=sys.stderr)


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
