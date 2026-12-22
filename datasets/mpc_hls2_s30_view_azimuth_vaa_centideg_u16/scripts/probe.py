#!/usr/bin/env python3
"""Discovery probe for mpc_hls2_s30_view_azimuth_vaa_centideg_u16.

Documentation only; download/build/verify never run it.

For each candidate land point it queries the Microsoft Planetary Computer
STAC API (collection hls2-s30, June-August 2024), keeps the MGRS tile with
the most granules over the point, groups that tile's granules by relative
orbit (proxy: the Sentinel-2 datatake sensing time-of-day in the HLS granule
ID, which repeats within about a minute on the same relative orbit and
shifts by >= 10 minutes between adjacent orbits), and for each orbit reads
only the first 64 KiB of the newest granule's VAA COG with an HTTP range
request. That prefix holds the COG header and the 229x229 NEAREST overview,
which is decoded to estimate the fill (40000) fraction. The lowest-fill
orbit is reported per tile together with the blob size and Content-MD5
from a HEAD request. All network I/O goes through curl (subprocess) so
~/.curlrc proxy settings apply.

Usage (run from a scratch directory):
    probe.py OUT.tsv
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hls_cog as cog  # noqa: E402

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS = "https://planetarycomputer.microsoft.com/api/sas/v1/token/hls2-s30"
DATETIME = "2024-06-01T00:00:00Z/2024-08-31T23:59:59Z"
PREFIX = 65536

# (continent, area, lon, lat): land points spread over continents and latitudes.
POINTS = [
    ("north_america", "iowa_corn_belt", -93.5, 41.0),
    ("north_america", "kansas_high_plains", -100.0, 38.5),
    ("north_america", "saskatchewan_prairie", -106.0, 52.0),
    ("north_america", "texas_llano_estacado", -101.8, 33.6),
    ("north_america", "california_central_valley", -120.0, 36.8),
    ("north_america", "mexican_plateau", -102.0, 22.5),
    ("north_america", "quebec_boreal", -75.0, 49.5),
    ("north_america", "alaska_interior", -147.0, 64.5),
    ("north_america", "nunavut_kivalliq_tundra", -97.0, 63.5),
    ("north_america", "arizona_colorado_plateau", -110.5, 35.0),
    ("north_america", "georgia_coastal_plain", -83.5, 32.0),
    ("south_america", "mato_grosso", -55.5, -13.0),
    ("south_america", "pampas", -61.0, -34.5),
    ("south_america", "gran_chaco", -61.0, -23.0),
    ("south_america", "amazon_solimoes", -63.0, -5.0),
    ("south_america", "bolivian_altiplano", -67.5, -18.5),
    ("south_america", "patagonia_steppe", -69.5, -45.0),
    ("south_america", "venezuela_llanos", -67.0, 8.0),
    ("south_america", "brazil_caatinga", -40.5, -8.5),
    ("europe", "france_beauce", 1.8, 48.2),
    ("europe", "spain_meseta", -3.5, 40.0),
    ("europe", "germany_thuringia", 10.8, 51.2),
    ("europe", "poland_mazovia", 20.0, 52.2),
    ("europe", "ukraine_poltava", 33.5, 49.5),
    ("europe", "finland_lakeland", 26.5, 62.5),
    ("europe", "russia_middle_volga", 48.0, 54.0),
    ("europe", "romania_wallachia", 25.5, 44.3),
    ("africa", "niger_sahel", 8.0, 13.5),
    ("africa", "algeria_sahara", 3.0, 27.0),
    ("africa", "ethiopia_highlands", 38.5, 9.0),
    ("africa", "congo_basin", 23.0, -2.0),
    ("africa", "zambia_plateau", 27.5, -14.0),
    ("africa", "south_africa_free_state", 27.0, -28.0),
    ("africa", "sudan_gezira", 33.0, 14.0),
    ("africa", "namibia_kalahari", 18.5, -21.0),
    ("africa", "mali_inner_niger", -5.0, 15.0),
    ("asia", "kazakhstan_steppe", 68.0, 51.0),
    ("asia", "punjab_india", 75.5, 30.5),
    ("asia", "deccan_plateau", 77.0, 17.0),
    ("asia", "north_china_plain", 115.5, 36.5),
    ("asia", "mongolia_steppe", 105.0, 47.0),
    ("asia", "west_siberia_taiga", 85.0, 58.0),
    ("asia", "iran_central_plateau", 54.0, 33.0),
    ("asia", "saudi_najd", 45.0, 24.5),
    ("asia", "thailand_khorat", 102.5, 15.5),
    ("asia", "yakutia_lena", 129.5, 62.0),
    ("asia", "tibet_changtang", 88.0, 32.5),
    ("oceania", "nsw_wheat_belt", 147.0, -33.0),
    ("oceania", "western_australia_wheatbelt", 118.0, -31.0),
    ("oceania", "queensland_central", 145.5, -23.0),
    ("oceania", "northern_territory_barkly", 134.5, -19.0),
    ("oceania", "south_australia_eyre", 135.5, -33.0),
]


def curl(args: list[str]) -> bytes:
    return subprocess.run(["curl", "-fsSL", "--retry", "6", "--retry-all-errors", "--retry-delay", "3",
                           "--max-time", "120", *args], check=True, capture_output=True).stdout


def head(url: str) -> dict[str, str]:
    out = curl(["-I", url]).decode("latin1")
    headers: dict[str, str] = {}
    for line in out.split("\r\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return headers


def search(lon: float, lat: float) -> list[dict]:
    body = {"collections": ["hls2-s30"], "intersects": {"type": "Point", "coordinates": [lon, lat]},
            "datetime": DATETIME, "limit": 250}
    feats = json.loads(curl(["-X", "POST", "-H", "Content-Type: application/json",
                             "--data", json.dumps(body), STAC]))["features"]
    return feats


def orbit_key(item_id: str) -> int:
    # HLS.S30.T15TVF.2024211T165851.v2.0 -> minutes since midnight of the datatake time
    t = item_id.split(".")[3].split("T")[1]
    return int(t[:2]) * 60 + int(t[2:4])


def main() -> None:
    out_path = Path(sys.argv[1])
    token = json.loads(curl([SAS]))["token"].lstrip("?")
    rows = []
    for continent, area, lon, lat in POINTS:
        try:
            feats = search(lon, lat)
        except subprocess.CalledProcessError as exc:
            print(f"search_failed {area}: {exc}", file=sys.stderr)
            continue
        by_tile: dict[str, list[dict]] = defaultdict(list)
        for f in feats:
            by_tile[f["id"].split(".")[2]].append(f)
        if not by_tile:
            print(f"no_items {area}")
            continue
        tile = sorted(by_tile, key=lambda t: (-len(by_tile[t]), t))[0]
        orbits: list[list[dict]] = []
        for f in sorted(by_tile[tile], key=lambda f: orbit_key(f["id"])):
            if orbits and abs(orbit_key(f["id"]) - orbit_key(orbits[-1][0]["id"])) <= 3:
                orbits[-1].append(f)
            else:
                orbits.append([f])
        best = None
        for group in orbits:
            f = sorted(group, key=lambda f: f["properties"]["datetime"], reverse=True)[0]
            url = f["assets"]["VAA"]["href"]
            signed = f"{url}?{token}"
            try:
                h = head(signed)
                size = int(h["content-length"])
                prefix = curl(["-r", f"0-{PREFIX - 1}", signed])
                n, ov = cog.decode_smallest_overview(prefix, size)
            except (subprocess.CalledProcessError, cog.CogError, KeyError) as exc:
                print(f"skip {f['id']}: {exc}", file=sys.stderr)
                continue
            fill = sum(1 for v in ov if v == cog.FILL) / len(ov)
            valid = [v for v in ov if v != cog.FILL]
            rec = {
                "continent": continent, "area": area, "lon": lon, "lat": lat, "mgrs_tile": tile,
                "item_id": f["id"], "platform": f["properties"]["platform"],
                "datetime": f["properties"]["datetime"], "orbit_minute": orbit_key(f["id"]),
                "orbit_groups": len(orbits), "orbit_granules": len(group),
                "size_bytes": size,
                "content_md5_hex": base64.b64decode(h.get("content-md5", "")).hex(),
                "ov_fill": round(fill, 5), "ov_min": min(valid) if valid else "",
                "ov_max": max(valid) if valid else "", "ov_distinct": len(set(valid)),
                "url": url,
            }
            print(f"{area} {f['id']} {f['properties']['platform']} size={size} ov_fill={fill:.4f} "
                  f"range={rec['ov_min']}..{rec['ov_max']}", flush=True)
            if best is None or rec["ov_fill"] < best["ov_fill"]:
                best = rec
        if best:
            rows.append(best)
    cols = list(rows[0].keys())
    with out_path.open("w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    print(f"wrote {len(rows)} tiles to {out_path}")


if __name__ == "__main__":
    main()
