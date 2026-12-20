# dwd_cdc_woodland_fire_danger_wbi_level_u8

DWD Climate Data Center **woodland fire danger index** (Waldbrandgefahrenindex,
WBI), recomputed with one model/input version (**v2-3--0**) over the whole
period. The value is the daily five-level forest-fire danger class (1 very low ..
5 very high) at German DWD and partner weather stations. One uint8 sample per
station holds its full historical daily record in date order.

- Source: <https://opendata.dwd.de/climate_environment/CDC/derived_germany/fire_danger_index/woodland/recomputed/historical/>
  (482 station `csv.gz` files, 18,771,489 bytes, all dated 03-Mar-2026, data
  from 1961 or the station start up to 2024-12-31)
- Description: `DESCRIPTION_fire_danger_index_woodland_recomputed.pdf`
  (v2-3--0, last edited 2026-03-09). It defines the levels: "Forest fire
  danger is divided into five danger levels: Level 1 (very low danger),
  Level 2 (low danger), Level 3 (moderate danger), Level 4 (high danger),
  Level 5 (very high danger)". It also gives the statistic: "daily values
  representing the highest hourly WBI value during daylight hours".
- License: CC BY 4.0. Evidence: `Terms_of_use.txt` (Status May 2024) and the
  COPYRIGHT section of the description PDF. Attribute Deutscher Wetterdienst.

## What the number is

The PDF describes the model. A specialised forest-stand model simulates the
microclimate and water balance inside a forest from hourly station weather
(temperature, humidity, wind, precipitation, snow depth, global and longwave
radiation, the radiation partly substituted). The litter and soil moisture
give a fire spread rate and the available fuel, and from these a fire
intensity. The intensity is expressed on an international five-level scale.
Three regional parameter sets are used, but every station shares the same
scale and the same daily lattice.

The level is therefore a modelled index (`derived_operational_numeric`), not
a direct measurement. It is a pinned DWD product, published natively as an
integer, and the federal states use it for forest-fire warnings. It is stored
unchanged.

## Selection and conversion

The rules are implemented twice: in `scripts/wbi.py` (build) and in
`scripts/verify_wbi.py` (an independent check).

- The file format is gzip, then latin-1 text with `;` separators. The header
  must be exactly `Stationsindex;Datum;WBI`. Every row must have 3 fields and
  the station id from the file name. Dates must be valid `YYYYMMDD` values in
  strictly increasing order. Any violation stops the build.
- `WBI` values 1..5 are written unchanged as uint8, one byte per day, in date
  order.
- Missing values: the realized build found no empty or `-999` value in any
  of the 7,797,820 rows. If a value is empty or `-999` (the DWD CDC convention), the
  row is dropped and counted. Any other value outside 1..5 stops the build.
  Calendar gaps are counted in the index and never filled or interpolated.
  In the realized build 12 of the 478 kept stations (555, 2044, 2174, 2323,
  2362, 3904, 4911, 4978, 5099, 5149, 6314, 13713) have whole-year gaps in
  their published record: 13 gaps (two at station 5149), 1,461 to 7,671
  missing days per affected station, 53,330 days in total. Their samples are the published rows concatenated in
  date order, and `date_gaps` / `missing_days_in_gaps` in the index say so.
- A station is kept when it has at least 1000 values and at least 2 distinct
  levels. This is expected to drop the 4 stations that hold only 1 or 2
  years: 860 (366 days), 3321, 4748 and 19207 (731 days each). The 4-year
  stations (1,461 days) are kept.
- The rolling `recent/` directory and the grassland sibling
  (`fire_danger_index/grassland`, GLFI, same 5-level structure) are left out.
  Bundling GLFI would add a symmetric sibling series.

There is one primary series, `wbi_level_u8`, and no auxiliary series. The
index rows carry the station name and Bundesland (from the stations list),
the first and last dates, the row and drop counts, the gap counts and the
per-level counts as metadata.

## Realized output

Build of 2026-12-20: 482 files, 7,797,820 rows, 0 missing rows dropped.
4 stations dropped (860: 366 values; 3321, 4748, 19207: 731 values each),
2,559 values in total. **478 samples, 7,795,261 values = 7,795,261 bytes.**
Sample sizes run from 1,461 to 23,376 values, median 16,802. The overall level
histogram (1..5) is 5,501,526 / 1,132,291 / 879,856 / 251,444 / 30,144:
70.6 % level 1 and 0.39 % level 5. The highest level-1 share of any single
station is 84.0 %. verify.sh enforces these totals. In the authoring
probes the long stations hold 19,724 to 23,376 days. Their level shares were
about 61-73 % level 1, 13-15 % level 2, 9-16 % level 3, 1.5-10 % level 4 and
0.03-2.8 % level 5. lzma compresses station 1001 to 0.174 of raw.

## Scripts

- `download.sh`: fetches the terms (the CC BY 4.0 text is required), the
  description PDF, the stations list and the listing. Hash changes produce a
  warning. `scripts/discover.py` re-derives the file list from the listing,
  accepting only v2-3--0 names, and compares it to `scripts/pinned_files.tsv`
  by name and size. Any drift stops the script unless
  `ALLOW_LISTING_DRIFT=1`. Files are fetched resumably with an exact size
  check, and their sha256 is checked against the pin (all 482 pinned from the
  first full download of 2026-12-20). Every file is
  then validated: gzip integrity, header, station id in the first and last
  rows, and values restricted to the lattice or the missing markers. Its
  sha256 goes into `download_inventory.tsv`.
- `build.sh`: writes `samples/<id>/wbi_level_u8/station_<id>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: re-derives every sample independently with the csv module and
  `strptime` date ordinals. It checks the bytes, sha256, index fields and the
  manifest totals. It fails on constant samples, on a missing level, or when
  one level makes up 80 % or more of all values.

## Relation to other recipes

- The host is shared with the accepted `dwd_cdc_hourly_total_cloud_cover_okta_u8`,
  `dwd_cdc_hourly_sunshine_duration_u8` and
  `dwd_cdc_hourly_present_weather_ww_code_u8`. Those are hourly *observations*
  from `observations_germany`. This recipe uses a different subtree
  (`derived_germany/fire_danger_index`), a different quantity (a modelled
  daily fire-danger class) and different files. The only shared resource is
  the CDC `Terms_of_use.txt`.
- `novelty.py` (patched copy; the repository copy crashes on an invalid IPv6
  URL in a manifest) was run with the terms fire danger, woodland, WBI,
  Waldbrand and burning index. It finds no recipe, registry or downstream
  match. The only term hit is a substring false positive ("wbi" in an
  OpenNeuro MEG recipe).
- Risk: this is a very low-entropy, run-heavy 5-symbol u8 stream. A Strict v2
  neighbour among the low-cardinality u8 state families (cloud okta, ww
  codes, other state or class sequences) is possible. The gate decides; the
  data will not be widened or remapped to avoid a WEAK verdict.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, 2026-12-20): verdict OK,
  not redundant, no fill warning (mode share 0.738 of sampled elements, below
  the 0.80 threshold). The best depth-3 OpenZL ratio is 7.86 (top op
  `zl.range_pack`) against a production geomean of 7.29 (gap -7.7 %). The
  nearest neighbour is `bike_sharing_uci:bike_weathersit` (also the
  Transformer training family `bike_weathersit`): fdist 0.148, just under the
  0.15 feature threshold, but d_bf 0.18 and c_top3 0.30, so not a clone. Next
  are the hemibrain tissue mask (fdist 0.184), the Digisonde ionogram
  amplitude (0.186) and the BCN tram traffic state (0.197). The DWD cloud okta
  and ww families are not among the nearest neighbours.
