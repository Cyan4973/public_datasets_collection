# dwd_cdc_hourly_total_cloud_cover_okta_u8

DWD Climate Data Center hourly **total cloud cover** (`V_N`, oktas 0..8) as
estimated by **human synoptic observers** (`V_N_I = 'P'`) at German stations.
Source: the full historical record of each station in the quality-controlled
`historical/` annual version. One uint8 sample per station.

- Source: <https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/cloudiness/historical/>
  (594 zips, 233,803,424 bytes, all dated 10-Jun-2026, data to 2025-12-31)
- License: CC BY 4.0 (`Terms_of_use.txt`, Status May 2024, and the COPYRIGHT
  section of the dataset description PDF v24.03). Attribute Deutscher
  Wetterdienst.

## Selection and conversion

`scripts/cloud.py` (build) and `scripts/verify_cloud.py` (independent check):

- `produkt_n_stunde_*.txt`, latin-1 and `;`-separated:
  `STATIONS_ID;MESS_DATUM;QN_8;V_N_I;V_N;eor`. Fields are space-padded and the
  header literally reads ` V_N`, so every field is stripped. MESS_DATUM must
  be strictly increasing, otherwise the build stops.
- Kept: `V_N_I == 'P'` (by human person, per the PDF) and `V_N` an integer 0..8,
  in file (time) order, written unchanged as uint8.
- Dropped and counted (per station in the index, totals in
  `filtered/<id>/ingest_stats.json`):
  - `V_N_I == 'I'` (by instrument, i.e. a ceilometer-derived algorithm). This
    is a different generation process. Many stations switched to it between
    the late 1990s and 2022 (e.g. Dresden-Klotzsche 01048 in 2022), and
    stations opened after automation (e.g. 00096 since 2019) have only `I`
    rows, so they yield no sample.
  - `V_N_I == -999`.
  - `V_N == -1`. This code is not documented in the PDF; it is the SYNOP "sky
    not discernible" state (fog), not an okta value.
  - `V_N == -999`.
- No gap filling. Older decades often hold 3 or 8 observations per day. The
  sample is the concatenation of the reported observer hours.
- A station is kept when it has at least 1000 observer values, at least 5
  distinct okta values, and no single value reaches 80%.

No calendar helpers, flags or quality levels (`QN_8`) are emitted. There is
one primary series and no auxiliary series.

## Realized output (build of 2026-12-15)

- 538 of 594 stations kept, 45,949,762 values and bytes in total. Values per
  sample: minimum 1,034, median about 8,205, maximum 620,153.
- 56 stations were excluded, all for having fewer than 1000 observer values.
  Most of them report only instrument rows. Together they held 7,222
  observer values.
- Of 69,357,727 rows in total, these were dropped: 20,864,499 instrument
  (`I`) rows, 2,337,487 observer rows with V_N = -1, and 198,748 rows with a
  missing V_N_I flag. Another 9 observer rows had V_N = 9 (WMO "sky
  obscured"), all at station 06312 in 2011.
- Histogram of oktas 0..8: 4.37M, 3.63M, 2.57M, 2.65M, 2.15M, 2.77M, 4.06M,
  10.38M, 13.38M (U-shaped, weighted towards overcast). The largest share of
  any single value in one station is 0.62.

## Scripts

- `download.sh`: terms (CC BY 4.0 text required), description PDF, station
  list and listing. `scripts/discover.py` re-derives the zip list from the
  listing and compares it to `scripts/pinned_files.tsv`; drift stops the
  script unless `ALLOW_LISTING_DRIFT=1`. Zips are fetched resumably with an
  exact size check. Each zip is then validated (CRCs, product and parameter
  members, product header, station id) and its sha256 is recorded in
  `download_inventory.tsv`.
- `build.sh`: writes `samples/<id>/total_cloud_cover_okta_u8/station_<id>.bin`
  and `index/<id>/samples.jsonl`.
- `verify.sh`: an independent csv-module re-derivation of every sample. It
  checks the bytes, sha256, index sizes, min/max and the manifest totals, and
  rejects degenerate output.

## Relation to other recipes

`dwd_cdc_hourly_sunshine_duration_u8` (accepted) uses the same portal but a
different product (`hourly/sun`, SD_SO minutes 0..60), different files and a
different quantity. Nothing from it is reused. No local recipe holds an
okta lattice. The accepted `open_meteo_hourly_cloud_cover` holds model
(reanalysis) cloud cover in percent as float32, for 5 locations over
2022-2023. That is a continuous gridded-model regime, not discrete human
observations in eighths.
