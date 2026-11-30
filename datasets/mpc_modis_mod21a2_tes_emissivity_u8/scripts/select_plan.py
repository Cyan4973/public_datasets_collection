#!/usr/bin/env python3
"""Derive sources.tsv from the probe screen (documentation; not run by download/build/verify).

Rule: among the 71 screened land candidate tiles (scripts/probe_screen_20261130.tsv,
2023 composites DOY 017/105/185/281), keep every tile whose embedded
QAPERCENTMISSINGDATA is <= 30 in BOTH the DOY 105 (2023-04-15..22) and
DOY 281 (2023-10-08..15) Terra MOD21A2 composites. That pair passed the most
tiles of the six possible pairs. Each kept (tile, composite) contributes its
three emissivity COGs (Emis_29, Emis_31, Emis_32). Rows are ordered by
region, tile, composite, band.

Usage: select_plan.py SCREEN.tsv OUT_sources.tsv
"""
from __future__ import annotations

import csv
import datetime as dt
import sys

DOYS = ("105", "281")
MAX_MISSING = 30
BANDS = ("29", "31", "32")
YEAR = 2023

AREAS = {
    "h17v06": ("africa", "sahara_west_mauritania_mali"), "h17v07": ("africa", "sahel_west_mali"),
    "h18v06": ("africa", "sahara_central_algeria_niger"), "h18v07": ("africa", "sahel_niger"),
    "h19v06": ("africa", "sahara_libya_chad"), "h19v07": ("africa", "sahel_chad"),
    "h20v06": ("africa", "sahara_east_libya_egypt"), "h20v07": ("africa", "sahel_sudan"),
    "h21v06": ("africa", "egypt_red_sea_hijaz"), "h21v07": ("africa", "sudan_eritrea"),
    "h19v10": ("africa", "angola_namib_north"), "h20v10": ("africa", "zambia_miombo"),
    "h20v11": ("africa", "kalahari_botswana"),
    "h22v06": ("asia", "arabia_central_rub_al_khali"), "h22v07": ("asia", "yemen_somalia"),
    "h22v05": ("asia", "iran_iraq_zagros"), "h23v05": ("asia", "iran_afghanistan_karakum"),
    "h24v06": ("asia", "pakistan_thar"), "h22v04": ("asia", "aral_kyzylkum"),
    "h23v04": ("asia", "kazakh_steppe"), "h24v04": ("asia", "dzungaria_altai"),
    "h24v05": ("asia", "taklamakan_west_tibet"), "h25v04": ("asia", "gobi_mongolia"),
    "h25v05": ("asia", "qaidam_tibet"), "h26v04": ("asia", "inner_mongolia_ne_china"),
    "h26v05": ("asia", "loess_plateau_sichuan"), "h26v06": ("asia", "south_china_indochina"),
    "h27v05": ("asia", "east_china_plain"), "h22v03": ("asia", "west_siberian_plain"),
    "h29v11": ("oceania", "great_sandy_gibson_desert"), "h30v11": ("oceania", "simpson_desert_central_australia"),
    "h31v11": ("oceania", "queensland_east_australia"),
    "h08v05": ("north_america", "mojave_sonoran_california"), "h09v05": ("north_america", "us_southwest_new_mexico"),
    "h10v04": ("north_america", "us_northern_great_plains"), "h10v05": ("north_america", "us_southern_plains_texas"),
    "h08v06": ("north_america", "sonora_chihuahua_mexico"), "h11v04": ("north_america", "us_midwest_corn_belt"),
    "h11v10": ("south_america", "altiplano_peru_bolivia"), "h12v11": ("south_america", "gran_chaco"),
    "h12v12": ("south_america", "monte_pampas_argentina"), "h13v10": ("south_america", "cerrado_brazil"),
    "h19v04": ("europe", "central_europe"),
    "h18v16": ("antarctica", "dronning_maud_land_ice_sheet"), "h19v16": ("antarctica", "east_antarctic_plateau_enderby"),
    "h20v16": ("antarctica", "east_antarctic_plateau_princess_elizabeth"),
}
REGION_ORDER = ["africa", "asia", "oceania", "north_america", "south_america", "europe", "antarctica"]


def main() -> None:
    screen, out = sys.argv[1], sys.argv[2]
    rows = list(csv.DictReader(open(screen, encoding="utf-8", newline=""), delimiter="\t"))
    by_tile: dict[str, dict[str, dict]] = {}
    for r in rows:
        by_tile.setdefault(r["tile"], {})[r["doy"]] = r
    kept = sorted((t for t, d in by_tile.items()
                   if all(k in d and int(d[k]["qa_missingdata"]) <= MAX_MISSING for k in DOYS)),
                  key=lambda t: (REGION_ORDER.index(AREAS[t][0]), t))
    missing_labels = [t for t in kept if t not in AREAS]
    if missing_labels:
        raise SystemExit(f"no area label for {missing_labels}")
    cols = ["region", "area", "tile", "band", "day_of_year", "start_date", "end_date", "item_id",
            "size_bytes", "content_md5_hex", "qa_missing_pct", "url"]
    with open(out, "w", encoding="utf-8", newline="") as fh:
        fh.write("\t".join(cols) + "\n")
        for t in kept:
            for doy in DOYS:
                r = by_tile[t][doy]
                start = dt.date(YEAR, 1, 1) + dt.timedelta(days=int(doy) - 1)
                end = start + dt.timedelta(days=7)
                assert r["start_datetime"].startswith(start.isoformat()) and r["end_datetime"].startswith(end.isoformat())
                for band in BANDS:
                    assert r[f"struct_ok_{band}"] == "1"
                    fh.write("\t".join([AREAS[t][0], AREAS[t][1], t, band, doy, start.isoformat(), end.isoformat(),
                                        r["item_id"], r[f"size_{band}"], r[f"md5_{band}"], r["qa_missingdata"],
                                        r[f"href_{band}"]]) + "\n")
    print(f"kept tiles={len(kept)} rows={len(kept) * len(DOYS) * len(BANDS)}", file=sys.stderr)


if __name__ == "__main__":
    main()
