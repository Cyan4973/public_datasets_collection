# dwd_cdc_hourly_sunshine_duration_u8

Hourly sunshine duration (`SD_SO`, integer minutes 0..60) from DWD's electronic
SONIe sunshine-energy sensors at German climate stations. One uint8 sample per
station.

- Source: DWD Climate Data Center open data,
  `observations_germany/climate/hourly/sun/historical/`. This is the
  quality-controlled annual version: zips dated 10-Jun-2026, data up to
  2025-12-31.
- License: CC BY 4.0. `Terms_of_use.txt` says: "The Creative Commons BY 4.0 -
  Licence "CC BY 4.0" apply. For detailed information see
  https://www.dwd.de/copyright (Status: May 2024)". The dataset description
  PDF (v24.03) repeats it.

## Scope

- Stations: all stations whose `bis_datum` in
  `SD_Stundenwerte_Beschreibung_Stationen.txt` is 2020 or later. That is 289
  of the 707 described stations, and one hist zip each: 247,703,364 bytes
  (2026-12-15). On that date the selection was identical to "zip file-name end
  date >= 20200101". `scripts/discover.py` derives the list from the directory
  listing, and `scripts/pinned_files.tsv` pins names and sizes.
- Rows: kept only when the day lies in both regimes below, and in no
  conflicting interval of either kind.
  1. Device: a SONIe interval in
     `Metadaten_Geraete_Stundensumme_Sonnenschein_<id>.txt`. That means
     Geraetetyp `SONIe Sonnenenergie-Sensor`, `... e2` or `... e3` with
     Messverfahren `Sonnenscheindauer, elektr.`.
  2. Data source: the SYNOP-derived, UTC-referenced interval in
     `Metadaten_Parameter_sd_stunde_<id>.txt` ("generiert aus stündlichen
     SYNOP-Meldungen (nach 01.04.2001)", "Stundenwerte in UTC").
- Excluded regimes, found while probing 13 stations:
  - Campbell-Stokes recorders. Their values sit on a 0.1 h = 6-minute lattice
    (11 distinct values).
  - SCAPP, CSD3 and CMP22-pyranometer periods. These are other electronic
    instruments, and a station with only SCAPP contributes nothing.
  - "Gerätetyp unbekannt" periods.
  - Data before 2001-04, in WOZ (true local solar time) from analog or
    first-generation MIRIAM/AFMS2 stations. Some of it is SONIe, but it uses
    a different time reference and pipeline.
- Lattice guard: a station-year is dropped when at least 50 of its values lie
  in 1..59 and fewer than 50% of those are off the 6-minute lattice. This
  catches Campbell-Stokes data mislabelled as electronic; probing showed such
  mislabels in the opposite direction. Genuine 1-minute data gives about 0.86
  off-lattice.
- Hours: 03..20 UTC only (18 per day; the product does not report night
  hours). Missing hours are not inserted.
- Missing: `-999` rows are dropped and counted. A non-integer or out-of-range
  value excludes the whole station.
- Thin or degenerate stations are excluded: under 1000 kept values, under 20
  distinct values, or one value at 95% or more.

## Realized output (build of 2026-12-15)

- 276 of the 289 selected stations kept: 26,530,653 uint8 values (= bytes).
  Per-station value count: min 7,380, median 105,413, max 162,040.
- 13 stations excluded:
  - 12 have no SONIe + SYNOP/UTC days (SCAPP, Campbell-Stokes or pyranometer
    only): 00342, 00403, 01503, 02485, 03268, 04177, 05109, 07367, 07368,
    07370, 13674, 15000.
  - 02023 Harburg has one non-integer value (`1.88`). By rule this excludes
    the whole station rather than dropping the row.
- Lattice guard: one station-year dropped, 06197 / 2000 (1,222 rows). This
  station's metadata labels its SYNOP/UTC interval from 2000-10-12, and the
  late-2000 values sit on the 6-minute lattice.
- Row accounting over all 78,228,013 product rows:
  - 51,555,756 lie outside the SONIe and SYNOP/UTC regime.
  - 961 have hours outside 03..20.
  - 2,882 are -999.
  - 1,222 fall in the lattice-dropped year.
- Zero fill: 0.582 overall. Per station it ranges from 0.536 to 0.630
  (median 0.581). The 60 fraction is 0.130. Every kept station has all 61
  distinct values.
- Years: electronic eras start between 2001 and 2020 and end between 2002 and
  2025. 82 kept stations switched from SONIe to SCAPP/CMP22 before 2020, so
  their samples stop early even though the station still reports.
- SONIe revisions in the full build:

  | Revision | n | zero fraction | 60 fraction | 1..59 values off the 6-min lattice |
  |---|---|---|---|---|
  | base | 19.76 M | 0.588 | 0.125 | 0.859 |
  | e2 | 2.36 M | 0.562 | 0.148 | 0.862 |
  | e3 | 4.41 M | 0.564 | 0.142 | 0.862 |

  These form one regime, the same 1-minute lattice and shape.
- Strict v2 (`zlsim.py gate`): verdict OK, not redundant, no sibling clones.
  - The nearest family is `tr_train:bf_snips_slots_coarse`: feature distance
    0.354 against the 0.15 threshold.
  - The u8 `met_station_obs` families (`noaa_isd_lite`, `bike_sharing_uci`)
    and `movebank_bas_gls_light_level_u8` are not among the 10 nearest
    neighbours, so all are farther than 0.58.

## Files

- `download.sh` fetches the terms (sha256-checked), the description PDF, the
  station list, the listing and the 289 zips (resumable, exact size). It
  checks each zip's CRCs, members, product header and station id, then writes
  `download_inventory.tsv` with sha256 values.
- `build.sh` runs `scripts/sunshine.py build`. Outputs:
  `samples/<id>/sunshine_minutes_u8/station_<id>.bin`,
  `index/<id>/samples.jsonl` (with station, years, zero/60 fractions, SONIe
  variants and drop counts) and `filtered/<id>/ingest_stats.json` (device and
  source census, exclusions, per-variant statistics, value histogram).
- `verify.sh` runs `scripts/verify_sun.py`, an independent csv and
  merged-interval re-derivation. It needs byte equality per station, the same
  kept-station set, correct index fields and sha256, values 0..60 with at
  least 20 distinct per station, an off-6-lattice share of at least 0.6 per
  station, at least 50 samples, and manifest totals equal to the realized
  output.

## Notes and risks

- The material is bimodal: many 0s (night-adjacent hours, overcast) and many
  60s. Winter-heavy stations have high zero fill, 53.6-63.0% across
  the kept stations, under the 80% warning.
- Clone risk was checked with the Strict v2 gate. See "Realized output".
- Daily and 10-minute sunshine products are not mixed in.
