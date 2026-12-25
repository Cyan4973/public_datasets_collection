#!/usr/bin/env python3
"""Deterministic granule selection for the SLSTR FRP F1 fire-pixel radiance recipe.

Usage (driven by discover.sh; network I/O stays in curl):
  select_granules.py slots                         slot ids, one per line
  select_granules.py body <slot>                   first STAC search body (JSON)
  select_granules.py next <page.json>              next-page body, or empty
  select_granules.py collect <slot> <page.json>... candidate rows (TSV, no header)
  select_granules.py select <candidates.tsv> <probes.tsv>   pinned plan (TSV)

Scope: Sentinel-3A/3B SLSTR SL_2_FRP (NTC, product baseline 004) granules
processed by IPF-SL-2-FRP 01.09 (processing_baseline FRP_NTC.004.08.02).
Probing on 2026-12-25 found 01.08 up to 2023-07-20 (S3A) and 01.09 from
2023-07-20 (S3B) / 2023-07-2x (S3A) to 2024-10-01, then 01.10 from
2024-10-20; 01.07/01.11/01.12 occur outside, and pre-2022 files carry no
processing_baseline attribute.  The IPF version is not a STAC property, so it
is checked from a 32 KiB range read of every probed file (and again on the
full file by download.sh and build.sh).

Slots are fire regions x fire seasons inside the 01.09 period.  Per slot:
  1. STAC search: collection, slot bbox, slot window (paged).
  2. Client side: frp-in href matching HREF_RE (``_NT_004.SEN3/FRP_in.nc``),
     file:size >= MIN_SIZE and file:checksum present, footprint centre
     (vertex mean of the outer ring) inside the slot bbox, one item per
     (platform, sensing start).
  3. The PROBE_PER_SLOT largest files (size desc, id) are probed: FRP_in.nc
     size grows with the fire list, so this concentrates the 32 KiB probes on
     fire-rich granules.  Measured on 237 southern-Africa granules
     (2023-08-01..10): every granule with >= 1,000 fires was >= 586 KB.
Selection (``select``), over all slots together:
  * probe OK, processing_baseline FRP_NTC.004.08.02, source IPF-SL-2-FRP 01.09,
    n_fires >= MIN_FIRES (1,000);
  * greedy by (n_fires desc, item id), at most QUOTA per slot, each item once;
  * near-duplicate exclusion: a granule is skipped when an already selected
    granule started less than DUP_HOURS (24 h) earlier/later AND its footprint
    centre lies within DUP_KM (500 km), i.e. same-day overlapping passes
    (S3A/S3B or adjacent-orbit sidelap over the same fires).  Passes over the
    same fire complex on different days are allowed: the fire list changes
    between days.
A slot "indonesia_2023" (Sumatra/Kalimantan, 2023-08-15..11-15) was probed on
2026-12-25 and dropped: none of its 150 largest FRP_in.nc reached 1,000 fires.
"""
from __future__ import annotations

import csv
import json
import math
import re
import sys

COLLECTION = "sentinel-3-slstr-frp-l2-netcdf"
MIN_SIZE = 550_000
PROBE_PER_SLOT = 150
MIN_FIRES = 1000
QUOTA = 60
DUP_HOURS = 24.0
DUP_KM = 500.0
BASELINE = "FRP_NTC.004.08.02"
PROCESSOR = "IPF-SL-2-FRP 01.09"
# slot id -> (description, bbox [W, S, E, N], window start, window end (inclusive day))
SLOTS = {
    "southern_africa_2023": ("Angola/Zambia/DRC/Mozambique miombo savanna, austral dry season 2023",
                             [10.0, -20.0, 41.0, 0.0], "2023-07-21", "2023-10-15"),
    "southern_africa_2024": ("Angola/Zambia/DRC/Mozambique miombo savanna, austral dry season 2024",
                             [10.0, -20.0, 41.0, 0.0], "2024-06-01", "2024-10-04"),
    "sahel_sudanian_savanna": ("West/Central African Sudanian-Guinean savanna, boreal dry season",
                               [-18.0, 3.0, 35.0, 15.0], "2023-11-10", "2024-02-29"),
    "madagascar": ("Madagascar, late dry season 2023",
                   [42.0, -26.0, 51.0, -11.0], "2023-09-01", "2023-11-30"),
    "amazon_cerrado_2023": ("southern Amazon arc of deforestation and Cerrado, 2023 burning season",
                            [-70.0, -20.0, -40.0, 0.0], "2023-08-01", "2023-11-15"),
    "amazon_cerrado_2024": ("southern Amazon, Cerrado, Bolivian lowlands, 2024 drought fire season",
                            [-70.0, -20.0, -40.0, 0.0], "2024-07-15", "2024-10-04"),
    "chaco_pantanal_2024": ("Gran Chaco, Pantanal and northern Argentina, 2024",
                            [-66.0, -32.0, -50.0, -20.0], "2024-06-01", "2024-10-04"),
    "northern_australia": ("northern Australian tropical savanna, late dry season 2023",
                           [120.0, -25.0, 150.0, -11.0], "2023-08-01", "2023-12-15"),
    "mainland_southeast_asia": ("Myanmar/Thailand/Laos/Cambodia agricultural and forest burning",
                                [92.0, 10.0, 110.0, 25.0], "2024-01-20", "2024-04-30"),
    "south_asia_spring": ("Indian subcontinent spring forest and crop-residue burning",
                          [72.0, 15.0, 92.0, 30.0], "2024-03-01", "2024-05-31"),
    "canada_boreal_2023": ("Canadian boreal forest, record 2023 season (late summer)",
                           [-130.0, 48.0, -95.0, 66.0], "2023-07-21", "2023-09-30"),
    "siberia_far_east_2024": ("Siberian taiga, Transbaikalia and Russian Far East, 2024",
                              [95.0, 45.0, 140.0, 66.0], "2024-04-15", "2024-09-15"),
    "mexico_central_america": ("Mexico and Central America dry-season burning",
                               [-105.0, 13.0, -83.0, 23.0], "2024-03-15", "2024-06-15"),
}
HREF_RE = re.compile(
    r"^https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/SLSTR/SL_2_FRP___/\d{4}/\d{2}/\d{2}/"
    r"(S3[AB])_SL_2_FRP____(\d{8}T\d{6})_\d{8}T\d{6}_\d{8}T\d{6}_[0-9A-Z_]+_(PS[12])_O_NT_004\.SEN3/FRP_in\.nc$"
)
CANDIDATE_FIELDS = ["slot", "item_id", "start_utc", "orbit_state", "relative_orbit", "absolute_orbit",
                    "centre_lon", "centre_lat", "url", "size_bytes", "md5_hex"]
PLAN_FIELDS = CANDIDATE_FIELDS + ["n_fires", "processing_baseline", "processor"]


def body(slot: str) -> str:
    _desc, bbox, start, end = SLOTS[slot]
    return json.dumps({
        "collections": [COLLECTION],
        "bbox": bbox,
        "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
        "limit": 1000,
    })


def next_body(page_path: str) -> str:
    doc = json.load(open(page_path, encoding="utf-8"))
    for link in doc.get("links", []):
        if link.get("rel") == "next" and link.get("body"):
            return json.dumps(link["body"])
    return ""


def centre(geometry: dict) -> tuple[float, float]:
    if geometry["type"] == "Polygon":
        ring = geometry["coordinates"][0]
    elif geometry["type"] == "MultiPolygon":
        ring = max((poly[0] for poly in geometry["coordinates"]), key=len)
    else:
        raise ValueError(f"unexpected geometry {geometry['type']}")
    pts = ring[:-1] if ring[0] == ring[-1] else ring
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def collect(slot: str, pages: list[str]) -> None:
    _desc, (west, south, east, north), _s, _e = SLOTS[slot]
    seen: dict[tuple[str, str], dict] = {}
    for page in pages:
        for item in json.load(open(page, encoding="utf-8")).get("features", []):
            asset = item.get("assets", {}).get("frp-in", {})
            href = asset.get("href", "")
            match = HREF_RE.match(href)
            props = item["properties"]
            if not match or props.get("s3:processing_timeliness") != "NT":
                continue
            size = int(asset.get("file:size") or 0)
            md5 = str(asset.get("file:checksum") or "")
            if size < MIN_SIZE or not re.fullmatch(r"[0-9a-f]{32}", md5):
                continue
            lon, lat = centre(item["geometry"])
            if not (west <= lon <= east and south <= lat <= north):
                continue
            key = (match.group(1), match.group(2))
            row = {
                "slot": slot,
                "item_id": item["id"],
                "start_utc": props["start_datetime"],
                "orbit_state": props["sat:orbit_state"],
                "relative_orbit": props["sat:relative_orbit"],
                "absolute_orbit": props["sat:absolute_orbit"],
                "centre_lon": f"{lon:.4f}",
                "centre_lat": f"{lat:.4f}",
                "url": href,
                "size_bytes": size,
                "md5_hex": md5,
            }
            # One item per (platform, sensing start): keep the lexicographically largest href
            # (latest processing time) if the archive holds duplicates.
            if key not in seen or row["url"] > seen[key]["url"]:
                seen[key] = row
    rows = sorted(seen.values(), key=lambda r: (-r["size_bytes"], r["item_id"]))
    print(f"slot={slot} eligible={len(rows)} probing={min(len(rows), PROBE_PER_SLOT)}", file=sys.stderr)
    writer = csv.DictWriter(sys.stdout, fieldnames=CANDIDATE_FIELDS, delimiter="\t", lineterminator="\n")
    for row in rows[:PROBE_PER_SLOT]:
        writer.writerow(row)


def _hours(a: str, b: str) -> float:
    from datetime import datetime

    fa = datetime.fromisoformat(a.replace("Z", "+00:00"))
    fb = datetime.fromisoformat(b.replace("Z", "+00:00"))
    return abs((fa - fb).total_seconds()) / 3600.0


def _km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


def select(candidates_path: str, probes_path: str) -> None:
    cands = list(csv.DictReader(open(candidates_path, encoding="utf-8"), fieldnames=CANDIDATE_FIELDS,
                                delimiter="\t"))
    probes = {}
    for line in open(probes_path, encoding="utf-8"):
        fields = line.rstrip("\n").split("\t")
        probes[fields[0]] = fields
    pool = []
    stats = {"probed": 0, "probe_error": 0, "other_baseline": 0, "few_fires": 0}
    for cand in cands:
        probe = probes.get(cand["item_id"])
        if probe is None:
            raise SystemExit(f"FATAL: no probe result for {cand['item_id']}")
        stats["probed"] += 1
        if probe[1] == "ERR":
            stats["probe_error"] += 1
            print(f"probe error {cand['item_id']}: {probe[2]}", file=sys.stderr)
            continue
        if probe[2] != BASELINE or probe[3] != PROCESSOR:
            stats["other_baseline"] += 1
            continue
        if probe[5] != cand["url"].rsplit("/", 2)[1]:
            raise SystemExit(f"FATAL: product_name {probe[5]} does not match href of {cand['item_id']}")
        if int(probe[6]) != int(cand["size_bytes"]):
            raise SystemExit(f"FATAL: HDF5 end-of-file {probe[6]} != STAC file:size for {cand['item_id']}")
        if int(probe[1]) < MIN_FIRES:
            stats["few_fires"] += 1
            continue
        pool.append({**cand, "n_fires": int(probe[1]), "processing_baseline": probe[2], "processor": probe[3]})
    pool.sort(key=lambda r: (-r["n_fires"], r["item_id"]))
    chosen: list[dict] = []
    per_slot: dict[str, int] = {}
    used: set[str] = set()
    dup = 0
    for row in pool:
        if row["item_id"] in used or per_slot.get(row["slot"], 0) >= QUOTA:
            continue
        lon, lat = float(row["centre_lon"]), float(row["centre_lat"])
        if any(_hours(row["start_utc"], c["start_utc"]) < DUP_HOURS
               and _km(lon, lat, float(c["centre_lon"]), float(c["centre_lat"])) < DUP_KM for c in chosen):
            dup += 1
            continue
        chosen.append(row)
        used.add(row["item_id"])
        per_slot[row["slot"]] = per_slot.get(row["slot"], 0) + 1
    order = list(SLOTS)
    chosen.sort(key=lambda r: (order.index(r["slot"]), r["start_utc"], r["item_id"]))
    writer = csv.DictWriter(sys.stdout, fieldnames=PLAN_FIELDS, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    for row in chosen:
        writer.writerow(row)
    print(f"select: {stats} eligible={len(pool)} near_duplicates_skipped={dup} chosen={len(chosen)} "
          f"per_slot={json.dumps({s: per_slot.get(s, 0) for s in order})}", file=sys.stderr)


def main() -> None:
    cmd = sys.argv[1]
    if cmd == "slots":
        print("\n".join(SLOTS))
    elif cmd == "body":
        print(body(sys.argv[2]))
    elif cmd == "next":
        print(next_body(sys.argv[2]))
    elif cmd == "collect":
        collect(sys.argv[2], sys.argv[3:])
    elif cmd == "select":
        select(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
