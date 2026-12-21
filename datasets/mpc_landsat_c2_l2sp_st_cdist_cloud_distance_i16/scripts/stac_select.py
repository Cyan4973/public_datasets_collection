#!/usr/bin/env python3
"""JSON / header helper for discover.sh and download.sh (no network I/O; curl does all requests).

Subcommands:
  body <wrs_path> <wrs_row>
      Print the STAC /search POST body for one WRS-2 path/row.
  next <previous_body.json> <page.json>
      Print the body of the next page (POST) or "GET <href>", or nothing.
  pick <cloud_target> <page.json> [<page.json> ...]
      Apply the scene rule and print one TSV line for the chosen item (or
      nothing): item_id, product_id, platform, datetime, cloud_cover,
      cloud_cover_land, sun_elevation, proj_rows, proj_cols, candidates, href
  sas <response.json>
      Print the anonymous SAS query string from a Planetary Computer
      /api/sas/v1/token response.
  ovr-range <header_prefix.bin>
      Validate IFD 0 of a header-only prefix (cdist_cog.structure, partial)
      and print "<width> <height> <first> <last>": the IFD-0 shape and the
      byte range holding every tile of the 1/8 overview (IFD 3).
  ovr-stats <header_prefix.bin> <overview_range.bin> <first>
      Inflate the 1/8 overview tiles and print a JSON summary (fraction of
      -9999 fill, zeros, values > 255, max) - a selection-time width-honesty
      estimate only; the build recomputes everything at full resolution.

Scene rule (deterministic), per fixed WRS-2 path/row and per-region cloud
target:
  - collection landsat-c2-l2, platform landsat-8 or landsat-9, instruments
    ["oli","tirs"], landsat:correction L2SP, landsat:collection_category T1,
    landsat:collection_number 02, landsat:wrs_type 2
  - datetime 2023-01-01 .. 2025-12-31, 3 <= eo:cloud_cover <= 30
  - asset cdist present with href .../level-2/standard/oli-tirs/<yyyy>/<ppp>/
    <rrr>/<product>/<product>_ST_CDIST.TIF on landsateuwest/landsat-c2
  - order by (|eo:cloud_cover - target|, datetime, id), take first.
"""
from __future__ import annotations

import json
import math
import os
import re
import struct
import sys
import zlib

COLLECTION = "landsat-c2-l2"
DATETIME = "2023-01-01T00:00:00Z/2025-12-31T23:59:59Z"
DATE_MIN, DATE_MAX = "2023-01-01", "2025-12-31"
CLOUD_MIN, CLOUD_MAX = 3.0, 30.0
PAGE_LIMIT = 250
PLATFORMS = {"landsat-8": "LC08", "landsat-9": "LC09"}
OVERVIEW_IFD = 3
HREF_RE = re.compile(
    r"^https://landsateuwest\.blob\.core\.windows\.net/landsat-c2/level-2/standard/oli-tirs/"
    r"(?P<year>\d{4})/(?P<path>\d{3})/(?P<row>\d{3})/"
    r"(?P<pid>LC0[89]_L2SP_\d{6}_\d{8}_\d{8}_02_T1)/(?P=pid)_ST_CDIST\.TIF$"
)


def cmd_body(args: list[str]) -> None:
    path, row = args
    if not (re.fullmatch(r"\d{3}", path) and re.fullmatch(r"\d{3}", row)):
        raise SystemExit(f"FATAL: bad WRS-2 path/row {path}/{row}")
    body = {
        "collections": [COLLECTION],
        "datetime": DATETIME,
        "query": {
            "platform": {"in": sorted(PLATFORMS)},
            "landsat:correction": {"eq": "L2SP"},
            "landsat:collection_category": {"eq": "T1"},
            "landsat:wrs_path": {"eq": path},
            "landsat:wrs_row": {"eq": row},
            "eo:cloud_cover": {"gte": CLOUD_MIN, "lte": CLOUD_MAX},
        },
        "limit": PAGE_LIMIT,
    }
    print(json.dumps(body, separators=(",", ":")))


def cmd_next(args: list[str]) -> None:
    previous = json.load(open(args[0], encoding="utf-8"))
    page = json.load(open(args[1], encoding="utf-8"))
    for link in page.get("links", []):
        if link.get("rel") != "next":
            continue
        method = str(link.get("method", "GET")).upper()
        if method == "POST" and isinstance(link.get("body"), dict):
            body = dict(previous)
            body.update(link["body"])
            print(json.dumps(body, separators=(",", ":")))
        else:
            print("GET " + link["href"])
        return


def _num(props: dict, key: str, item_id: str) -> float:
    if key not in props or props[key] is None:
        raise SystemExit(f"FATAL: item {item_id} lacks property {key!r}")
    return float(props[key])


def cmd_pick(args: list[str]) -> None:
    target = float(args[0])
    candidates = []
    seen = set()
    for path in args[1:]:
        page = json.load(open(path, encoding="utf-8"))
        if page.get("type") != "FeatureCollection":
            raise SystemExit(f"FATAL: {path} is not a STAC FeatureCollection")
        for feature in page.get("features", []):
            item_id = feature["id"]
            if item_id in seen:
                continue
            seen.add(item_id)
            if feature.get("collection") not in (None, COLLECTION):
                raise SystemExit(f"FATAL: item {item_id} from collection {feature.get('collection')!r}")
            p = feature.get("properties", {})
            prefix = PLATFORMS.get(p.get("platform"))
            wrs = f"{p.get('landsat:wrs_path')}{p.get('landsat:wrs_row')}"
            if prefix is None or not re.fullmatch(rf"{prefix}_L2SP_{wrs}_\d{{8}}_02_T1", item_id):
                continue
            if (p.get("instruments") != ["oli", "tirs"] or p.get("landsat:correction") != "L2SP"
                    or p.get("landsat:collection_category") != "T1"
                    or p.get("landsat:collection_number") != "02" or str(p.get("landsat:wrs_type")) != "2"):
                continue
            when = str(p.get("datetime", ""))
            if not (DATE_MIN <= when[:10] <= DATE_MAX):
                continue
            cloud = _num(p, "eo:cloud_cover", item_id)
            if not (CLOUD_MIN <= cloud <= CLOUD_MAX):
                continue
            asset = feature.get("assets", {}).get("cdist") or {}
            href = str(asset.get("href", "")).split("?", 1)[0]
            m = HREF_RE.match(href)
            if not m:
                continue
            if m.group("path") + m.group("row") != wrs:
                raise SystemExit(f"FATAL: cdist of {item_id} has unexpected href {href}")
            pid = m.group("pid")
            if pid[:25] != item_id[:25]:
                raise SystemExit(f"FATAL: product id {pid} does not match item {item_id}")
            bands = asset.get("raster:bands") or [{}]
            if bands[0].get("data_type") != "int16" or bands[0].get("nodata") != -9999 \
                    or abs(float(bands[0].get("scale", 0)) - 0.01) > 1e-12:
                raise SystemExit(f"FATAL: cdist of {item_id} raster:bands unexpected: {bands}")
            shape = p.get("proj:shape") or [0, 0]
            land = p.get("landsat:cloud_cover_land")
            candidates.append(((abs(cloud - target), when, item_id),
                               [item_id, pid, p["platform"], when, cloud, "NA" if land is None else land,
                                _num(p, "view:sun_elevation", item_id), int(shape[0]), int(shape[1]), href]))
    if not candidates:
        return
    candidates.sort(key=lambda c: c[0])
    row = candidates[0][1]
    row.insert(9, len(candidates))
    print("\t".join(str(v) for v in row))


def cmd_sas(args: list[str]) -> None:
    doc = json.load(open(args[0], encoding="utf-8"))
    value = str(doc.get("token", "")).lstrip("?")
    if not value or "sig=" not in value:
        raise SystemExit("FATAL: Planetary Computer SAS response has no signature")
    print(value)


def _cog():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import cdist_cog  # noqa: E402
    return cdist_cog


def cmd_ovr_range(args: list[str]) -> None:
    cog = _cog()
    head = open(args[0], "rb").read()
    info = cog.structure(head, partial=True)
    ifds = cog.parse_ifds(head, partial=True)
    if len(ifds) <= OVERVIEW_IFD:
        raise SystemExit(f"FATAL: only {len(ifds)} IFDs in the probed header")
    ov = ifds[OVERVIEW_IFD]
    offs, counts = ov.get(324), ov.get(325)
    if not isinstance(offs, list) or not isinstance(counts, list):
        raise SystemExit("FATAL: overview tile table outside the probed header")
    first, last = min(offs), max(o + c for o, c in zip(offs, counts)) - 1
    print(info["width"], info["height"], first, last)


def cmd_ovr_stats(args: list[str]) -> None:
    cog = _cog()
    head = open(args[0], "rb").read()
    blob = open(args[1], "rb").read()
    first = int(args[2])
    ov = cog.parse_ifds(head, partial=True)[OVERVIEW_IFD]
    w, h, tw, th = ov[256][0], ov[257][0], ov[322][0], ov[323][0]
    across = math.ceil(w / tw)
    n = fill = zero = gt = 0
    vmax = -32768
    for k, (o, c) in enumerate(zip(ov[324], ov[325])):
        raw = zlib.decompress(blob[o - first:o - first + c])
        vals = struct.unpack(f"<{tw * th}h", raw)
        tx, ty = k % across, k // across
        cw = min(tw, w - tx * tw)
        for r in range(min(th, h - ty * th)):
            for v in vals[r * tw:r * tw + cw]:
                n += 1
                if v == -9999:
                    fill += 1
                    continue
                zero += v == 0
                gt += v > 255
                vmax = max(vmax, v)
    print(json.dumps({"ovr_shape": [h, w], "ovr_fill": round(fill / n, 4), "ovr_zero": round(zero / n, 4),
                      "ovr_gt255": round(gt / n, 4), "ovr_max": vmax}, sort_keys=True))


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, args = argv[1], argv[2:]
    if cmd == "body" and len(args) == 2:
        cmd_body(args)
    elif cmd == "next" and len(args) == 2:
        cmd_next(args)
    elif cmd == "pick" and len(args) >= 2:
        cmd_pick(args)
    elif cmd == "sas" and len(args) == 1:
        cmd_sas(args)
    elif cmd == "ovr-range" and len(args) == 1:
        cmd_ovr_range(args)
    elif cmd == "ovr-stats" and len(args) == 3:
        cmd_ovr_stats(args)
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
