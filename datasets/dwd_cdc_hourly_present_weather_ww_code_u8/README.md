# dwd_cdc_hourly_present_weather_ww_code_u8

DWD Climate Data Center hourly **present-weather code** (`WW`, WMO code table
4677, ww 00..99) as reported by **human synoptic observers** at German
stations. Source: the quality-controlled `historical/` annual version of the
hourly `weather_phenomena` product. One uint8 sample per station, restricted
by a single rule to the manual hourly observing practice from 1992 on.

- Source: <https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/weather_phenomena/historical/>
  (303 zips, 286,748,057 bytes, all dated 10-Jun-2026, data to 2025-12-31;
  listing of 2026-12-16 pinned in `scripts/pinned_files.tsv`)
- License: CC BY 4.0 (`Terms_of_use.txt`, Status May 2024, and the COPYRIGHT
  section of the dataset description PDF v24.03). Attribute Deutscher
  Wetterdienst.
- Code table: `recent/Wetter_Beschreibung.txt` (DWD's definition of every WW
  value, documentation only): `-1` = "Wetter wurde nicht gemeldet" (weather
  not reported), 0..99 = WMO 4677 ww, 100..199 = automatic-station wawa.

## Why this selection (homogeneity)

Author-phase probes of 7 zips (00222, 00906, 01219, 02014 Hannover, 02338,
03987 Potsdam, 05480 Werl) showed three code-usage regimes in the same column:

| era | practice | typical top codes |
|---|---|---|
| up to 1980 | every observation coded, "no weather" as 0..3 (mostly 2) | 2 ≈ 26-31%, 10, 1, 3 |
| 1981-1989/90 | every observation coded, "no weather" mostly 0 | 0 ≈ 36-63% |
| 1990 (West) / 1991 (East) on | ww omitted when nothing significant: WW = -1 in ~50-65% of hours | 10, 21, 61, 25 (each 6-30%), 0..3 only 5-15% |

Cadence also changes: many stations report 3-hourly or 8 times a day before
the 1980s/1990s (about 2,900 rows/year), and from the late 1990s to the 2020s
stations switch to automatic wawa codes (100..199), often with a mixed switch
year (e.g. Hannover 2022, Potsdam 2020).

One rule is therefore applied to every station (`scripts/ww.py`):

- a station-year qualifies when its **calendar year is ≥ 1992**, it has
  **≥ 8000 product rows** (hourly cadence; `-1` rows count because they are
  reported hours), and it contains **no WW in 100..199** (no automatic code
  table, switch years are dropped whole; wawa is never remapped);
- inside qualifying years, rows with **WW 0..99** are kept in time order and
  written unchanged as uint8; `-1` and `-999` are dropped and counted;
- no gap filling; samples are the concatenation of reported codes;
- a station is kept with **≥ 10,000 values**, ≥ 10 distinct codes and no code
  at ≥ 80% (the 0/2/10 fill check of the screener; probes show max top share
  0.25 and 0..3 share ≤ 0.13 in this era).

`MESS_DATUM` must be strictly increasing (duplicates stop the build).
`WW_Text` is never read. `QN_8` is ignored (quality level, not a selector).
Why 1992 rather than 1991: the build-phase audit of the first run (with a
1991 cut) showed that every kept station-year from 1991 on is in the omission
practice (WW = -1 share >= 0.26, median 0.59), but 1991 is a transition year:
in 23 of 65 qualifying station-years of 1991 codes 0..3 still make up 43-48%
of reported hours, against a median of 0.06-0.12 per year and never more than
0.25 in any station-year from 1992 to 2025. The cut therefore moved to 1992 for
every station (stations already converted in 1990 or 1991 lose those years
in exchange for one uniform cut point).

## Realized output

Build of 2026-12-16 (`filtered/<id>/ingest_stats.json`):

- 121 stations kept, 182 excluded: 171 have no qualifying station-year
  (automatic before 1992, or never at hourly cadence in the manual era) and
  11 have only 1-2 qualifying years (3,403-9,316 values, below 10,000):
  00044, 01303, 01832, 03093, 03921, 03997, 05440, 05467, 05642, 05697, 15000.
- 2,207 qualifying station-years, 1992-2025 (about 108 stations per year in
  the late 1990s, falling to about 10 per year by 2022-2025 as stations
  switch to automatic wawa).
- 7,941,088 values = 7,941,088 bytes; per station min 11,022, median 63,734,
  max 151,686.
- Of 66,454,975 product rows: 18,464,510 before 1992, 6,701,067 in years with
  < 8000 rows, 21,966,156 in years with wawa codes, 11,318,890 WW = -1 in
  qualifying years (dropped), 63,264 in excluded stations.
- Overall top codes: 10 (mist, 18.9%), 61, 21, 25, 60, 2, 71, 63, 51, 1. All
  100 codes appear. Code 0 is almost unused in this era (805 values).
  Largest single-code share in a station: 0.355. Largest share of codes 0..3
  in a station: 0.118.

## Scripts

- `download.sh`: terms (CC BY 4.0 text required), description PDF, code table
  (must define -1 as not reported), station list and listing.
  `scripts/discover.py` re-derives the zip list from the listing and compares
  it to `scripts/pinned_files.tsv`; drift stops the script unless
  `ALLOW_LISTING_DRIFT=1`. Zips are fetched resumably (`curl -C -`, stall-based
  speed limit) with an exact size check, then validated (CRCs, product and
  parameter members, product header, station id) and inventoried by sha256.
- `build.sh`: writes `samples/<id>/present_weather_ww_code_u8/station_<id>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: an independent csv-module re-derivation of every sample. It
  checks the bytes, sha256, index sizes, min/max and the manifest totals, and
  rejects degenerate output.

## Relation to other recipes

Same portal as the accepted `dwd_cdc_hourly_total_cloud_cover_okta_u8`
(`hourly/cloudiness`, V_N oktas 0..8) and `dwd_cdc_hourly_sunshine_duration_u8`
(`hourly/sun`, minutes 0..60), but a different product directory, different
files and a different quantity: a ~100-symbol categorical-ordinal weather
code with event persistence, not a 9-level or 61-level lattice. Nothing is
reused from those recipes' downloads.
