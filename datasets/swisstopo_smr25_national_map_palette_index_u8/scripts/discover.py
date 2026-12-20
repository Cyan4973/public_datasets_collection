#!/usr/bin/env python3
"""Document and re-derive the pinned sheet selection in sources.tsv.

Not called by download.sh. Run from a scratch directory, e.g.
  cd /tmp/x && python3 -I <recipe>/scripts/discover.py --out sources.tsv

Selection rule (probed 2026-12-20):
 1. Page the STAC items of collection ch.swisstopo.pixelkarte-farbe-pk25.noscale
    (limit=100, follow rel=next) -> 703 items, 260 sheets. Item ids are
    swiss-map-raster25_<edition-year>_<sheet>.
 2. Keep the regular 4-digit sheets 1000-1999 (the 22xx ids are composite
    special sheets), take the latest edition year per sheet, and require a
    'komb' asset with eo:gsd 1.25 (drops 1012 and 1032, whose latest item only
    carries 2.5 m assets) -> 253 sheets.
 3. Interior sheets only: all 8 grid neighbours exist, where neighbours are
    found from the bbox centres with the median bbox width/height as the grid
    step and a 30% tolerance. This removes the national-border and perimeter
    sheets with out-of-perimeter areas -> 166 sheets.
 4. Sort by sheet number and take positions floor(step*j + step/2), j=0..5,
    step = 166/6 (north-to-south spread).
 5. Fill guard: range-GET IFD0 and every third tile row (rows 0,3,...,18),
    LZW-decode them (bottom padding cropped) and require the sampled mode
    share <= 0.75. A failing target is replaced by the next interior sheet in
    sheet order. (2026-12-20: no target needed replacing; sampled mode
    shares 0.452-0.731.)
 Selected: 1089 1135 1185 1216 1251 1290 (editions 2022-2024).

sources.tsv pins the asset href, byte size (HTTP Content-Length), the SHA-256
from the STAC checksum:multihash (prefix 1220 = sha2-256, 32 bytes), the
IFD0 colour-map SHA-256 and the sampled mode share. Network I/O uses curl.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import statistics
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smr_tiff  # noqa: E402

STAC = ("https://data.geo.admin.ch/api/stac/v0.9/collections/"
        "ch.swisstopo.pixelkarte-farbe-pk25.noscale/items?limit=100")
COUNT = 6
MODE_GUARD = 0.75


def curl(*args: str) -> bytes:
    return subprocess.check_output(["curl", "-sfL", "--max-time", "120", *args])


def head_size(url: str) -> int:
    out = curl("-I", url).decode("latin-1")
    sizes = [int(l.split(":", 1)[1]) for l in out.splitlines() if l.lower().startswith("content-length:")]
    return sizes[-1]


def colormap_sha256(cmap: list[int]) -> str:
    return hashlib.sha256(struct.pack(f"<{len(cmap)}H", *cmap)).hexdigest()


def sampled_mode_share(url: str) -> tuple[dict, float, int]:
    head = curl("-r", "0-1048575", url)

    def read_at(off, n):
        if off + n <= len(head):
            return head[off:off + n]
        return curl("-r", f"{off}-{off + n - 1}", url)

    prof = smr_tiff.read_ifd0(read_at)
    smr_tiff.check_profile(prof)
    tw, th, w, h = prof["tile_width"], prof["tile_height"], prof["width"], prof["height"]
    across, down = -(-w // tw), -(-h // th)
    cnt: collections.Counter = collections.Counter()
    n = 0
    for ty in range(0, down, 3):
        ks = range(ty * across, (ty + 1) * across)
        offs = [prof["tile_offsets"][k] for k in ks]
        cs = [prof["tile_byte_counts"][k] for k in ks]
        lo, hi = min(offs), max(o + c for o, c in zip(offs, cs))
        blob = curl("-r", f"{lo}-{hi - 1}", url)
        rows = min(th, h - ty * th)
        for k, o, c in zip(ks, offs, cs):
            tile = smr_tiff.lzw_decode(blob[o - lo:o - lo + c], tw * th)
            cols = min(tw, w - (k % across) * tw)
            for r in range(rows):
                seg = tile[r * tw:r * tw + cols]
                cnt.update(seg)
                n += len(seg)
    return prof, cnt.most_common(1)[0][1] / n, len(cnt)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    items, url = [], STAC
    while url:
        page = json.loads(curl(url))
        items += page["features"]
        url = next((l["href"] for l in page["links"] if l["rel"] == "next"), None)
    print(f"items={len(items)}", file=sys.stderr)
    byid = {i["id"]: i for i in items}
    editions: dict[str, list[int]] = collections.defaultdict(list)
    for it in items:
        _, year, sheet = it["id"].split("_")
        editions[sheet].append(int(year))
    latest = {}
    for sheet, years in editions.items():
        if not (len(sheet) == 4 and sheet.startswith("1")):
            continue
        item = byid[f"swiss-map-raster25_{max(years)}_{sheet}"]
        komb = [(k, a) for k, a in item["assets"].items()
                if a.get("geoadmin:variant") == "komb" and a.get("eo:gsd") == 1.25]
        if len(komb) != 1:
            continue
        b = item["bbox"]
        latest[sheet] = (item, komb[0], ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), (b[2] - b[0], b[3] - b[1]))
    print(f"regular latest-edition sheets with 1.25 m komb={len(latest)}", file=sys.stderr)
    dl = statistics.median(v[3][0] for v in latest.values())
    dt = statistics.median(v[3][1] for v in latest.values())
    centres = {s: v[2] for s, v in latest.items()}
    interior = []
    for s, (x, y) in centres.items():
        nb = 0
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                if i == 0 and j == 0:
                    continue
                tx, ty = x + i * dl, y + j * dt
                if any(abs(c[0] - tx) < 0.3 * dl and abs(c[1] - ty) < 0.3 * dt
                       for s2, c in centres.items() if s2 != s):
                    nb += 1
        if nb == 8:
            interior.append(s)
    interior.sort()
    print(f"interior={len(interior)}", file=sys.stderr)
    step = len(interior) / COUNT
    chosen: list[tuple] = []
    for j in range(COUNT):
        pos = int(step * j + step / 2)
        while True:
            sheet = interior[pos]
            if sheet in [c[0] for c in chosen]:
                pos += 1
                continue
            item, (asset_name, asset), _, _ = latest[sheet]
            prof, share, distinct = sampled_mode_share(asset["href"])
            print(f"probe sheet={sheet} mode_share={share:.3f} distinct={distinct}", file=sys.stderr)
            if share <= MODE_GUARD:
                break
            pos += 1
        mh = asset["checksum:multihash"].lower()
        if not (mh.startswith("1220") and len(mh) == 68):
            raise SystemExit(f"unexpected multihash {mh}")
        chosen.append((sheet, item["id"].split("_")[1], item["id"], asset_name, asset["href"],
                       head_size(asset["href"]), mh[4:], prof["width"], prof["height"],
                       colormap_sha256(prof["colormap"]), f"{share:.3f}", asset["updated"]))
    with args.out.open("w") as fh:
        fh.write("sheet\tedition_year\titem_id\tasset_name\turl\tsize_bytes\tsha256\twidth\theight"
                 "\tcolormap_sha256\tsampled_mode_share\tasset_updated\n")
        for row in chosen:
            fh.write("\t".join(map(str, row)) + "\n")
    print(f"wrote {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
