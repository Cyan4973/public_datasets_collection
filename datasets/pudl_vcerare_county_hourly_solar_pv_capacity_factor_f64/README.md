# pudl_vcerare_county_hourly_solar_pv_capacity_factor_f64

This recipe collects the **Vibrant Clean Energy (VCE) Resource Adequacy Renewable
Energy (RARE) Power Dataset**, as distributed by Catalyst Cooperative's PUDL project
under CC-BY-4.0. The series is **capacity_factor_solar_pv**: the modelled hourly
available capacity factor of a utility solar PV plant (fixed axis, tilted at latitude,
DC output). It is a dimensionless fraction of nameplate, averaged over the NOAA HRRR
3 km cells of one contiguous-US county (or the part of a Great Lake in one state).
Each sample is one place (`state` + `place_name`) over report year 2023: 8,760 hourly
values in `hour_of_year` order. Values are native Parquet DOUBLE, copied bit-exactly
to little-endian float64.

Attribution: data produced by **Vibrant Clean Energy, LLC** (RARE Power Dataset) and
distributed by **Catalyst Cooperative** (PUDL), both under CC-BY-4.0.

## Source

- Object: `https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop/v2026.12.0/out_vcerare__hourly_available_capacity_factor.parquet`.
  The bucket is anonymous and not requester-pays, and the release prefix is versioned. The object is
  3,960,276,429 B with multipart ETag `6663b1e42cf5b3eb6fdacd698a67eef5-76`, last modified 2026-12-09.
  It was written by Polars 2.2.0 with ZSTD and holds 300,161,400 rows in 3,002 row groups of
  100,000 rows. Report years run from 2014 to 2024, ordered by year, then state and place, then hour.
  When pinned on 2026-12-20, `stable/` served the same object (same size and ETag). The recipe uses
  the versioned key.
- `resources.tsv` pins the key, size, ETag, footer length (3,224,753), footer SHA-256, row count,
  row-group count, the target year, the number of selected row groups (274) and the byte total of
  the needed chunks (118,664,209). `discover.sh` re-resolves it (`RELEASE=...`).
- License: `v2026.12.0/pudl_parquet_datapackage.json` (SHA-256 pinned, the same object the accepted
  `pudl_epamats_*` recipe pins) names CC-BY-4.0 at package level and on
  `out_vcerare__hourly_available_capacity_factor`. The resource description states: "The data in
  this table were produced by Vibrant Clean Energy, and are licensed to the public under the
  Creative Commons Attribution 4.0 International license (CC-BY-4.0)." The PUDL data-source page
  <https://docs.catalyst.coop/pudl/en/latest/data_sources/vcerare.html> says the same.
  `download.sh` re-checks the license entries, the VCE statement, the resource path, the primary
  key and the types of the six used fields.

## Acquisition (`download.sh`)

The script fetches the footer and reads each row group's `report_year` min/max statistics. It
selects the 274 row groups (2455 to 2728) whose range covers 2023. Two of them share rows with
2022 or 2024 and are filtered per row. Only six column chunks are range-fetched per selected
row group: `report_year`, `hour_of_year`, `state`, `place_name`, `county_id_fips` and
`capacity_factor_solar_pv`. That makes 1,644 ranges and 118,664,209 B. Adding the 3,224,761 B
footer, the 3,363,235 B datapackage and a 1-byte probe gives **125,252,206 B** in total, about
3.2% of the object. Every range response must return the pinned ETag, the object size and the
exact chunk length. The footer must match its SHA-256. Once all chunks are present,
`scripts/vce.py check` decodes all of them. It requires a full panel: every 2023 place has exactly
8,760 rows, there are at least 3,000 places, and the maximum value is plausible. Only then is
`.complete` written. Row groups that fail to decode are deleted so they get refetched. Re-runs
skip chunks that are already complete.

## Decode

`scripts/vcepq.py` is the pure-stdlib Parquet reader of the accepted
`pudl_epamats_hourly_unit_mercury_mass_lbs_f64` recipe, copied unchanged except for the module
name. It handles Thrift compact, ZSTD through Python 3.14 `compression.zstd`, PLAIN and
PLAIN/RLE_DICTIONARY encodings, RLE/bit-packed definition levels, dictionary pages, and data
pages v1 and v2 (v2 levels are stored outside the compressed block). It checks the encoding of
every page and fails on anything else. This file uses dictionary pages plus RLE_DICTIONARY v1
pages for the key columns. Each DOUBLE solar chunk is one PLAIN v1 page. This was checked on
row groups 2455, 2456 and 2600: per chunk, 5 dictionary pages, 5 RLE_DICTIONARY pages and 1 PLAIN
page, with no nulls. `scripts/selftest_vcepq.py` builds synthetic INT64, DOUBLE and BYTE_ARRAY
chunks (uncompressed and ZSTD; dictionary, PLAIN, dictionary-overflow and v2 layouts; nulls;
-0.0, subnormal and NaN-payload doubles) and checks that corrupted chunks are rejected. It runs
before every download, build and verify.

## Record and policy

- Record: `(state, place_name)` for `report_year == 2023`. The table's primary key is
  `(state, place_name, datetime_utc)`. `county_id_fips` is null for lakes, and a lake appears
  once per state it touches. FIPS is therefore recorded but is not part of the key. A place-year
  with more than one FIPS value is fatal.
- A place-year is contiguous in the file but can straddle two row groups, so it is reassembled
  across them and ordered by `hour_of_year`. Hours must be exactly 1..8760, or the build fails.
  PUDL drops 31 December in leap years.
- Dropped place-years (kept out whole, never imputed): any null value (PUDL notes that a few
  counties are too small for the HRRR grid), any NaN, infinite or negative value, a constant
  profile, or one value covering at least 80% of the hours. Exact byte-identical profiles
  (places mapped to the same HRRR cells) are deduplicated: the first in (state, place_name)
  order is kept, and the dropped places are listed on its index row
  (`identical_profile_places_dropped`) and in `ingest_stats.json`.
- Values above 1 are kept. PUDL documents CF up to about 1.1 during cold, sunny hours. The index
  records `above_one_count` per sample.
- Not emitted: `capacity_factor_onshore_wind` (a different physical regime; probe values are
  generic full-mantissa floats, zlib 1.08x), `capacity_factor_offshore_wind` (mostly zero for
  inland places), `latitude`/`longitude` (constant per place) and `datetime_utc` (redundant with
  `hour_of_year`). Report years other than 2023 are not collected: one year already covers every
  place and gives about 218 MB, so more years would add volume in the same regime.

## Output

- `samples/<id>/capacity_factor_solar_pv/2023_<state>_<fips|nofips>_<place_name>.f64`: raw
  little-endian float64, 8,760 values (70,080 B). Name bytes outside `[A-Za-z0-9-]` are written
  as `~XX`.
- `index/<id>/samples.jsonl`: the required fields, plus `report_year`, `state`, `place_name`,
  `county_id_fips`, `first_hour_of_year`/`last_hour_of_year`, `zero_count`, `above_one_count`,
  `min`/`max` (taken from the stored float64), `sha256` and `identical_profile_places_dropped`.
- `filtered/<id>/ingest_stats.json`: row counters, decode page and encoding counts, drop counts
  and details, and series totals (zero share, values above 1).
- Realized scope (build of 2026-12-20): 3,115 place-years for 2023 (11 without FIPS, i.e. lake
  portions); 12 dropped as constant (all-zero profiles: Lake Michigan (IN), Keweenaw MI and ten
  small Virginia independent cities; every hour is exactly 0.0, presumably places the VCE
  county-to-HRRR mapping leaves empty, stored as zeros rather than nulls); 0 with nulls, 0 invalid, 0 dominant-value, 0 exact-duplicate profiles. Kept: 3,103
  samples x 8,760 values = 27,182,280 values, 217,458,240 B. Zero share 47.3% median, 48.2%
  max per sample; 7 values above 1 (max 1.00912).

## Verify (`verify.sh`)

`verify.sh` decodes the chunks again and re-derives each 2023 place-year independently. Values
are placed into 8,760 hour slots instead of being appended and sorted, and a repeated or missing
hour is fatal. It applies the same drop and duplicate policy, then compares sample bytes and every
index field. It checks the manifest's `sample_count` and `total_size_bytes`, rejects constant
samples, samples that are at least 80% zeros, and any negative or NaN value, and enforces the
acceptance floors and the 1 GB cap.

## Caveats

- These are model outputs (HRRR weather model plus the VCE power model), not measurements.
- About 47% of values are exact night-time zeros. This is below the 80% fill threshold, and the
  drop policy rejects any place-year at or above it.
- Nearest families by shape: `oedi_inspire_agrivoltaic_ground_irradiance_f64` (simulated hourly
  irradiance in W/m², with night zeros) and PVDAQ string current (measured).
