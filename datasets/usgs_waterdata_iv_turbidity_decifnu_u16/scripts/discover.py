#!/usr/bin/env python3
"""One-time site discovery for usgs_waterdata_iv_turbidity_decifnu_u16.

Run by discover.sh (NOT by download.sh). It pages the keyless USGS Water Data
OGC API with curl at a slow pace and writes the pinned candidate list
`sites.tsv` that download.sh consumes. Re-running it later may produce a
different list (new or retired gages); the committed sites.tsv is the pin.

Steps
1. Page collections/time-series-metadata (JSON, cursor `next` links) for
   parameter_code=63680, computation_identifier=Instantaneous,
   primary=Primary.
2. Keep series with unit_of_measure=_FNU, statistic_id=00011,
   computation_period_identifier=Points, no sublocation_identifier, and a
   period of record covering the whole target water year.
3. Keep monitoring locations with exactly one such series.
4. Look up those locations in collections/monitoring-locations (comma id
   batches) and keep site_type_code == "ST" (Stream); this drops tidal
   streams (ST-TS), estuaries, lakes/reservoirs, canals, ditches, wells.
5. Sort the eligible population by monitoring_location_id (USGS station
   numbers are ordered downstream within hydrologic basins, so the order is
   geographic) and take an evenly spaced deterministic subset of
   MAX_SITES entries when the population is larger.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.parse

BASE = "https://api.waterdata.usgs.gov/ogcapi/v1/collections"
WY_BEGIN = "2022-10-01T00:00:00+00:00"
WY_END = "2023-10-01T00:00:00+00:00"
PAUSE_S = 4.5
UA = "openzl-public-datasets-usgs-iv-turbidity-u16/1.0"


def fetch_json(url: str) -> dict:
    for attempt in range(8):
        proc = subprocess.run(
            ["curl", "-sS", "-L", "--compressed", "--max-time", "300",
             "-A", UA, "-w", "\n%{http_code}", url],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        body, _, code = proc.stdout.rpartition(b"\n")
        code = code.decode().strip()
        if proc.returncode == 0 and code == "200":
            time.sleep(PAUSE_S)
            return json.loads(body)
        wait = min(300, 15 * (2 ** attempt))
        print(f"retry attempt={attempt} rc={proc.returncode} http={code} wait={wait}s url={url[:160]}",
              file=sys.stderr, flush=True)
        time.sleep(wait)
    raise SystemExit(f"giving up on {url}")


def page_series() -> list[dict]:
    params = {
        "parameter_code": "63680",
        "computation_identifier": "Instantaneous",
        "primary": "Primary",
        "f": "json",
        "limit": "10000",
        "skipGeometry": "true",
        "properties": "id,monitoring_location_id,begin,end,sublocation_identifier,"
                      "unit_of_measure,statistic_id,computation_period_identifier",
    }
    url = f"{BASE}/time-series-metadata/items?" + urllib.parse.urlencode(params, safe=",")
    rows: list[dict] = []
    while url:
        page = fetch_json(url)
        feats = page.get("features", [])
        for f in feats:
            p = dict(f["properties"])
            p["id"] = f.get("id", p.get("id"))
            rows.append(p)
        print(f"series page returned={len(feats)} total={len(rows)}", flush=True)
        url = next((l["href"] for l in page.get("links", []) if l.get("rel") == "next"), None)
        if not feats:
            break
    return rows


def norm_ts(text: str | None) -> str:
    return (text or "").replace(" ", "T")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--raw-dir", required=True)
    ap.add_argument("--max-sites", type=int, default=100000)
    args = ap.parse_args()

    series = page_series()
    with open(f"{args.raw_dir}/series_raw.json", "w") as h:
        json.dump(series, h)
    by_site: dict[str, list[dict]] = {}
    for s in series:
        site = s.get("monitoring_location_id") or ""
        by_site.setdefault(site, []).append(s)
    qualifying: dict[str, dict] = {}
    multi: list[str] = []
    for site, items in by_site.items():
        good = [
            s for s in items
            if s.get("unit_of_measure") == "_FNU"
            and s.get("statistic_id") == "00011"
            and s.get("computation_period_identifier") == "Points"
            and not s.get("sublocation_identifier")
            and norm_ts(s.get("begin")) <= WY_BEGIN
            and norm_ts(s.get("end")) >= WY_END
        ]
        if len(good) == 1 and site.startswith("USGS-"):
            qualifying[site] = good[0]
        elif len(good) > 1:
            multi.append(site)
    print(f"series={len(series)} sites={len(by_site)} single_qualifying_sites={len(qualifying)} "
          f"dropped_multi_series_sites={len(multi)} {sorted(multi)}", flush=True)

    sites = sorted(qualifying)
    site_type: dict[str, str] = {}
    for i in range(0, len(sites), 150):
        batch = sites[i:i + 150]
        params = {
            "id": ",".join(batch),
            "f": "json",
            "limit": "1000",
            "skipGeometry": "true",
            "properties": "id,site_type_code,state_name",
        }
        url = f"{BASE}/monitoring-locations/items?" + urllib.parse.urlencode(params, safe=",")
        page = fetch_json(url)
        for f in page.get("features", []):
            p = f["properties"]
            site_type[f.get("id", p.get("id"))] = f"{p.get('site_type_code')}\t{p.get('state_name')}"
        print(f"locations looked_up={min(i + 150, len(sites))}/{len(sites)}", flush=True)
    with open(f"{args.raw_dir}/site_types.json", "w") as h:
        json.dump(site_type, h)

    type_counts: dict[str, int] = {}
    for s in sites:
        code = site_type.get(s, "(missing)").split("\t")[0]
        type_counts[code] = type_counts.get(code, 0) + 1
    print(f"site_type_counts={dict(sorted(type_counts.items()))}", flush=True)
    eligible = [s for s in sites if site_type.get(s, "").split("\t")[0] == "ST"]
    print(f"eligible_stream_sites={len(eligible)}", flush=True)
    if len(eligible) > args.max_sites:
        n = len(eligible)
        chosen = [eligible[(k * n) // args.max_sites] for k in range(args.max_sites)]
    else:
        chosen = eligible
    with open(args.output, "w") as h:
        h.write("monitoring_location_id\ttime_series_id\tstate_name\tseries_begin\tseries_end\n")
        for site in chosen:
            s = qualifying[site]
            state = site_type[site].split("\t")[1]
            h.write(f"{site}\t{s['id']}\t{state}\t{norm_ts(s['begin'])}\t{norm_ts(s['end'])}\n")
    print(f"pinned_sites={len(chosen)} population={len(eligible)} output={args.output}", flush=True)


if __name__ == "__main__":
    main()
