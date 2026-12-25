#!/usr/bin/env python3
"""Discovery probe for mpc_modis_mod11a1_day_view_zenith_angle_u8.

Documentation of how sources.tsv was resolved; not run by build/verify.

For each requested 2023 date it runs ONE Planetary Computer STAC search on
collection modis-11A1-061 with platform=terra (all ~330 Terra MOD11A1 items
of a day fit in one page of limit 1000, no 'next' link), keeps the single
item whose ID matches 'MOD11A1.A2023<DOY>.<tile>.061.<13-digit production
timestamp>' for each candidate tile, and fetches its Day_view_angl COG
(about 50-110 KB) with the anonymous SAS signature, recording the blob size
and Content-MD5. Each COG is decoded with the recipe parser
(mod11a1_cog.decode_primary: strict IFD0 structure, metadata and 0..130/255
value checks), and the decoded fill (255) fraction, valid min/max and
distinct count are written to the output TSV. select_plan.py applies the
clear-fraction rule to that TSV to write sources.tsv.

Network I/O goes through curl (subprocess) so ~/.curlrc proxy settings apply.

Rows are appended to OUT.tsv as they are measured; a rerun skips (tile, date)
pairs already present, so an interrupted probe resumes.

Usage: probe.py OUT.tsv FETCH_DIR DATES TILES_TSV
  DATES     comma-separated YYYY-MM-DD list
  TILES_TSV tab-separated region, area, tile (header row)
"""
from __future__ import annotations

import base64
import hashlib
import csv
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mod11a1_cog as cog  # noqa: E402

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS = "https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs"
COLLECTION = "modis-11A1-061"


def curl(args: list[str]) -> bytes:
    return subprocess.run(["curl", "-fsSL", "--retry", "6", "--retry-all-errors", "--retry-delay", "3",
                           "--max-time", "180", *args], check=True, capture_output=True).stdout


def fetch(url: str, out: Path) -> dict[str, str]:
    hdr = out.with_suffix(".hdr")
    subprocess.run(["curl", "-fsS", "--retry", "6", "--retry-all-errors", "--retry-delay", "3",
                    "--max-time", "120", "-D", str(hdr), "-o", str(out), url], check=True)
    headers: dict[str, str] = {}
    for line in hdr.read_bytes().decode("latin-1").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    hdr.unlink()
    return headers


def main() -> None:
    out_path, fetch_dir, dates, tiles_tsv = sys.argv[1], Path(sys.argv[2]), sys.argv[3].split(","), sys.argv[4]
    fetch_dir.mkdir(parents=True, exist_ok=True)
    with open(tiles_tsv, encoding="utf-8", newline="") as fh:
        tiles = list(csv.DictReader(fh, delimiter="\t"))
    token = json.loads(curl([SAS]))["token"].lstrip("?")
    fields = ["region", "area", "tile", "date", "day_of_year", "item_id", "size_bytes", "content_md5_hex",
              "eo_cloud_cover", "decode_ok", "fill_fraction", "valid_min", "valid_max", "valid_distinct", "error", "url"]
    done: set[tuple[str, str]] = set()
    if Path(out_path).is_file():  # resume: rows are appended as they are measured
        with open(out_path, encoding="utf-8", newline="") as fh:
            done = {(r["tile"], r["date"]) for r in csv.DictReader(fh, delimiter="\t")}
    else:
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write("\t".join(fields) + "\n")
    for date in dates:
        day = dt.date.fromisoformat(date)
        doy = day.timetuple().tm_yday
        body = json.dumps({"collections": [COLLECTION], "datetime": f"{date}T00:00:00Z/{date}T23:59:59Z",
                           "query": {"platform": {"eq": "terra"}}, "limit": 1000})
        page = json.loads(curl(["-H", "Content-Type: application/json", "-X", "POST", "-d", body, STAC]))
        if any(link.get("rel") == "next" for link in page.get("links", [])):
            raise SystemExit(f"STAC search for {date} is paginated; raise limit or shard")
        by_tile: dict[str, list[dict]] = {}
        for f in page["features"]:
            m = re.fullmatch(rf"MOD11A1\.A{day.year}{doy:03d}\.(h\d\dv\d\d)\.061\.\d{{13}}", f["id"])
            if m:
                by_tile.setdefault(m.group(1), []).append(f)
        print(f"date={date} doy={doy:03d} terra_items={len(page['features'])} tiles={len(by_tile)}", file=sys.stderr)
        for t in tiles:
            tile = t["tile"]
            if (tile, date) in done:
                continue
            hits = by_tile.get(tile, [])
            if len(hits) != 1:
                print(f"{tile} {date}: {len(hits)} Terra items; skipped", file=sys.stderr)
                continue
            item = hits[0]
            href = item["assets"][cog.ASSET]["href"]
            out = fetch_dir / f"{item['id']}_{cog.ASSET}.tif"
            headers = fetch(f"{href}?{token}", out)
            data = out.read_bytes()
            md5 = base64.b64decode(headers.get("content-md5", "")).hex()
            if md5 != hashlib.md5(data).hexdigest() or int(headers.get("content-length", -1)) != len(data):
                raise SystemExit(f"{item['id']}: Content-MD5/Content-Length disagree with fetched bytes")
            row = {"region": t["region"], "area": t["area"], "tile": tile, "date": date, "day_of_year": f"{doy:03d}",
                   "item_id": item["id"], "size_bytes": len(data), "content_md5_hex": md5,
                   "eo_cloud_cover": item["properties"].get("eo:cloud_cover", ""), "decode_ok": 0,
                   "fill_fraction": "", "valid_min": "", "valid_max": "", "valid_distinct": "", "error": "", "url": href}
            try:
                grid = cog.decode_primary(data, item["id"], tile, date)
                present = set(grid)
                valid = sorted(v for v in present if v != cog.NODATA)
                row.update(decode_ok=1, fill_fraction=f"{grid.count(cog.NODATA) / len(grid):.6f}",
                           valid_min=valid[0] if valid else "", valid_max=valid[-1] if valid else "",
                           valid_distinct=len(valid))
            except cog.CogError as exc:
                row["error"] = str(exc)[:200]
            with open(out_path, "a", encoding="utf-8", newline="") as fh:
                csv.DictWriter(fh, fieldnames=fields, delimiter="\t", lineterminator="\n").writerow(row)
            print(f"{tile} {date} fill={row['fill_fraction']} cc={row['eo_cloud_cover']} bytes={len(data)} "
                  f"ok={row['decode_ok']} {row['error']}", file=sys.stderr)


if __name__ == "__main__":
    main()
