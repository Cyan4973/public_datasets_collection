# dwd_cdc_derived_soil_daily_grass_topsoil_moisture_nfk_u8

The DWD Climate Data Center **derived soil product v2**, column **BFGL01_AG**.
It is daily soil moisture in the 0-10 cm layer, under grass, on a standard
loamy-silt soil. The unit is integer percent of plant-available water capacity
(% nFK, *nutzbare Feldkapazität*). The values are computed by DWD's
agrometeorological water-balance model AMBAV for German weather stations. One
uint8 sample per station holds its full daily record in date order.

- Source: <https://opendata.dwd.de/climate_environment/CDC/derived_germany/soil/daily/historical/>
  has 493 station `.txt.gz` files, 223,694,829 bytes, listed on 2026-12-20.
  485 files are dated 01-Feb-2026 and hold data to 2025-12-31. The other 8
  are dated 01-Feb-2025 or 13-Mar-2024: these stations' records end earlier.
- Description: `BESCHREIBUNG_derived_ermany_soil_daily_historical_de_v2.pdf`
  (German; v2, issued 2024-01-01, last edited 2024-03-13). The typo in the
  file name is DWD's. It defines the column as "Bodenfeuchte unter Gras bei
  lehmigem Schluff zwischen 0 - 10cm (BFGL01_AG) in %nFK". It states that
  all soil-moisture values come from the AMBAV model, and that the loamy
  silt has a wilting point of 13 vol% and a field capacity of 37 vol%.
  Coverage starts 1991-01-01.
- License: CC BY 4.0. The CDC-wide `Terms_of_use.txt` (Status May 2024)
  says: "The Creative Commons BY 4.0 - Licence "CC BY 4.0" apply". The
  COPYRIGHT section of the description PDF predates those terms and still
  cites GeoNutzV, the earlier attribution-only federal geodata terms. The
  current CC BY 4.0 statement is taken as governing, as in the other accepted
  DWD CDC recipes. Attribute Deutscher Wetterdienst.

## What the number is

AMBAV (Braunschweig agromet research unit) simulates the soil water balance
of standard crops and soils. It uses hourly station temperature, dew point,
wind, precipitation, global radiation and long-wave radiation. Where radiation
is not measured, substitutes are used. The 0-10 cm layer under grass reacts
fastest. In dry spells it dries slowly, by 1 to 4 % nFK per day. On rain days
it jumps upward. In winter it rests on plateaus near or above field capacity
(110 to 128 %). 0 % nFK is the wilting point and 100 % is field capacity;
above 100 means wetter than field capacity. The authoring probes observed
values from 1 to 129.

The value is a modelled quantity (`derived_operational_numeric`), not an
in-situ measurement. It is a DWD-published model product, version v2,
distributed natively as an integer column, and it is stored unchanged.

## Selection and conversion

The rules are implemented twice: in `scripts/soil.py` (build) and in
`scripts/verify_soil.py` (an independent check using the csv module).

- The file format is gzip, then latin-1 text. Tokens are separated by `;`
  and padded with spaces, and every row ends in `eor` plus trailing spaces.
  The header must start with `Stationsindex;Datum` and end with `eor`.
  **BFGL01_AG is located by header name** and must occur exactly once.
- Every row must have the header's token count, end in `eor`, carry the
  station id from the file name, and hold a valid `YYYYMMDD` date. Dates must
  be strictly increasing. Any violation stops the build.
- Each BFGL01_AG integer from 0 to 255 is written unchanged as one uint8 per
  day, in date order.
- Missing values: the authoring probes found no marker in 17 station files
  (181,168 rows). The full download found the DWD sentinel `-9999` in 6 of
  493 files, 1,323 BFGL01_AG values in total. These are whole-row
  model-missing days, where every BF*/VR*/ZF* column is -9999, mostly in
  the first year of a station's record. If a value is empty, `-9999`,
  `-999`, `-99`, `-99.9` or `-999.0` (the DWD CDC conventions), the row is
  dropped and counted. Any
  other token stops the build: a decimal, a negative value, a value above
  255, or text. Calendar gaps are counted in the index and never filled or
  interpolated.
- A station is kept when it has at least 1000 values and at least 2 distinct
  values. 3 stations fall below this (see Realized output).
- **Only BFGL01_AG is emitted.** These columns are left out on purpose:
  - the deeper layers BFGL02..06_AG and the 0-60 cm totals for grass, winter
    cereal and maize on sand and loamy silt (BFGS/BFGL/BFWS/BFWL/BFMS/BFML_AG).
    They are sibling quantities of the same model, and adding them would
    create sibling clones;
  - the soil temperatures TS*;
  - the frost and thaw depths ZFUMI, ZTKMI and ZTUMI. ZFUMI overlaps the
    accepted DWD frost-depth grid family;
  - the evapotranspiration columns VPG* and VR*.

There is one primary series, `bfgl01_ag_nfk_u8`, and no auxiliary series.
The index rows carry the station name and Bundesland (from the stations list,
which is byte-identical to the WBI product's list), the first and last dates,
the row, drop and gap counts, and the distinct-value count. Index min/max are
computed from the stored uint8 bytes.

## Realized output

Build of 2026-12-20 (files listed and downloaded that day):

- 493 station files, 5,459,116 rows. 1,323 BFGL01_AG values were `-9999`
  and dropped (6 files, see above). 11 calendar gaps cover 32,145 days in 10
  stations. They are multi-year holes in a station's record, from 2 to 14
  years long (e.g. station 2323 is missing 5,114 days). The kept days are
  written back to back in date order; nothing is filled.
- 3 stations are excluded because they have fewer than 1000 values:
  860 (731 values), 19856 (329) and 20098 (365).
- **490 samples, 5,456,368 uint8 values = 5,456,368 bytes.** Sample sizes
  range from 1,096 to 12,784 values (median 12,784, a full 1991-2025 record).
- Values range from 1 to 129 with 129 distinct values. The mode is 114, with
  a 3.3 % share, and 65.4 % of values are above 100 % nFK. The lowest
  per-station distinct count is 83 (station 3307).

## Scripts

- `download.sh` fetches the terms (the CC BY 4.0 text is required), the
  description PDF, the stations list and the listing. Hash changes produce a
  warning. `scripts/discover.py` re-derives the file list from the listing,
  accepting only v2 station names. It compares the list to
  `scripts/pinned_files.tsv` by name and size. Any drift stops the script
  unless `ALLOW_LISTING_DRIFT=1` is set. Files are fetched resumably into
  `.part` files with curl (`-C -`, stall detection, no `--max-time`) and must
  match the exact size. The sha256 is checked for the 17 files pinned at
  authoring. Every file is then validated: gzip integrity, BFGL01_AG in the
  header, station id, row width and `eor` in the first and last rows, and
  every BFGL01_AG token an integer from 0 to 255 or a missing marker. Each
  file's sha256 goes into `download_inventory.tsv`.
- `build.sh` writes `samples/<id>/bfgl01_ag_nfk_u8/station_<id>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-derives every sample independently. It checks the bytes,
  sha256, the index fields and the manifest totals. It fails on a constant
  sample, on a sample with fewer than 20 distinct values, on fewer than 50
  distinct values overall, or when one value makes up 80 % or more of all
  values.

## Relation to other recipes

- The host is shared with seven accepted DWD CDC u8 recipes. The closest is
  `dwd_cdc_woodland_fire_danger_wbi_level_u8` (`derived_germany/fire_danger_index`,
  a five-level fire-danger class). This recipe uses a different subtree
  (`derived_germany/soil`), a different quantity (a soil-water percentage
  with about 130 levels) and different files. The only shared resources are
  the CDC `Terms_of_use.txt` and the common station table. This is the 8th
  DWD CDC u8 recipe; archive concentration is a fair concern for the judge.
- `dwd_cdc_grids_germany_daily_frost_depth_cm_u8` uses `grids_germany`
  rasters. The station files here also carry a frost-depth column (ZFUMI),
  which is not used.
- Other soil-moisture families are `esacci_sm_combined_daily_soil_moisture_f32`
  (a satellite grid, f32) and `ukceh_cosmos_uk_tdt_soil_vwc_30min_i16`
  (in-situ TDT, i16). None of them is at 8 bits or modelled.
- Strict v2 gate (`tools/autocollect/zlsim.py gate`) on the full build,
  2026-12-20: verdict **STRONG**, not redundant, no sibling-clone, fill or
  interleave warning (mode share 0.045). The best depth-3 ratio is 1.868
  (top op `zl.delta_int`), at production parity (gap -0.05 %). The nearest
  neighbour is `ncei_idd_ionosonde_hourly_critical_frequency_u8:foes_0p1mhz_u8`
  at fdist 0.439, d_bf 0.18 and c_top3 0.33. The thresholds are fdist 0.15,
  d_bf 0.05 and c_top3 0.10. Next come the ionosonde fbEs (0.445), the
  statlog Landsat NIR band (0.483, d_bf 0.034 but c_top3 0.036) and the
  ionosonde/`tr_ood` foF2 (0.48 to 0.53). The DWD WBI and SNOTEL snow-depth
  families are not among the ten nearest neighbours. The authoring probe of
  17 stations gave the same picture (fdist 0.441, ratio 1.86).
