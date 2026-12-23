#!/usr/bin/env python3
"""Pin the MVK DCP-rev hourly elevation locations (one-time discovery).

Inputs are two CWMS Data API catalog responses fetched by discover.sh:
  catalog/TIMESERIES?office=MVK&like=^[^.]+\\.Elev\\.Inst\\.1Hour\\.0\\.DCP-rev$&page-size=5000
  catalog/LOCATIONS?office=MVK&page-size=5000
Selection (deterministic given the two responses):
  * office MVK, name matching the exact regex above (one parameter, one
    interval, one version);
  * catalog extent covers the whole 2016-01-01T00Z .. 2026-01-01T00Z window
    (earliest-time <= window start, latest-time >= window end);
  * location name, public name, long name and description must not mention a
    piezometer, seepage, groundwater or relief well (open-water surface
    elevation only).
Output: TSV sorted by location name.
"""
import argparse
import json
import re
import sys

NAME_RE = re.compile(r"^[^.]+\.Elev\.Inst\.1Hour\.0\.DCP-rev$")
WINDOW_START = "2016-01-01T00:00:00Z"
WINDOW_END = "2026-01-01T00:00:00Z"
EXCLUDE_RE = re.compile(r"piezo|seepage|groundwater|ground water|relief well|\bwells?\b", re.I)


def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ts-catalog", required=True)
    ap.add_argument("--loc-catalog", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()
    ts = json.load(open(args.ts_catalog, encoding="utf-8"))
    locs = {e["name"]: e for e in json.load(open(args.loc_catalog, encoding="utf-8"))["entries"]}
    rows, dropped = [], []
    for e in ts["entries"]:
        name = e["name"]
        if e.get("office") != "MVK" or not NAME_RE.match(name) or e.get("units") != "m":
            dropped.append((name, "not_mvk_dcp_rev_elev"))
            continue
        ext = (e.get("extents") or [{}])[0]
        loc = name.split(".")[0]
        meta = locs.get(loc, {})
        text = " ".join(clean(meta.get(k)) for k in ("name", "public-name", "long-name", "description")) + " " + loc
        if EXCLUDE_RE.search(text):
            dropped.append((name, "non_surface_water_location"))
            continue
        if not (ext.get("earliest-time", "9") <= WINDOW_START and ext.get("latest-time", "0") >= WINDOW_END):
            dropped.append((name, "extent_does_not_cover_window"))
            continue
        rows.append([loc, name, ext["earliest-time"], ext["latest-time"], ext.get("last-update", ""),
                     clean(meta.get("kind")), clean(meta.get("type")), clean(meta.get("vertical-datum")),
                     clean(meta.get("public-name"))])
    rows.sort(key=lambda r: r[0])
    with open(args.output, "w", encoding="utf-8") as fh:
        fh.write("location\tts_name\tearliest_time\tlatest_time\tlast_update\tkind\ttype\tlocation_vertical_datum\tpublic_name\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")
    print(f"catalog_entries={len(ts['entries'])} pinned={len(rows)} dropped={len(dropped)}", file=sys.stderr)
    for name, why in dropped:
        print(f"dropped\t{why}\t{name}", file=sys.stderr)


if __name__ == "__main__":
    main()
