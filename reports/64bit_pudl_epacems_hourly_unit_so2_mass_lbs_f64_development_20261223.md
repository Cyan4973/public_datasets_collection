# PUDL EPA CEMS hourly unit SO2 mass float64 development

## Outcome

Accepted `pudl_epacems_hourly_unit_so2_mass_lbs_f64` from the pinned Catalyst
Cooperative PUDL release v2026.12.0, table `core_epacems__hourly_emissions`.
Acceptance came after one repair cycle.

The recipe collects hourly stack sulfur-dioxide mass (`so2_mass_lbs`, pounds)
reported to EPA CAMD under 40 CFR Part 75 by SO2 continuous emission monitors at
US fossil-fuel electric generating units. Each sample is one EPA emissions unit
(`plant_id_epa` + `emissions_unit_id_epa`) over one reporting year. It is
distinct from the accepted `pudl_epamats_hourly_unit_mercury_mass_lbs_f64` family,
which uses a different PUDL table, pollutant and instrument (the MATS Hg CEMS or
sorbent trap). It is also distinct from `epa_campd_hourly_unit_gross_load_mw_u16`,
which is gross load at a different width. No stack criteria-pollutant mass family
existed at any width.

Repair 1, requested by the previous judge, restricted the series to one reporting
tick lattice (0.1 lb). It dropped 768 unit-years that report on the 0.001-lb
lattice, either for the whole year or in alternating blocks within the year.

## Source and rights

- Object: `https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop/v2026.12.0/core_epacems__hourly_emissions.parquet`
  - 4,883,852,052 B, multipart ETag `b3f039c0c5e90c82af14004eacc105b8-94`, Last-Modified 2026-12-09.
  - Written by Polars 2.2.0 with ZSTD; 1,026,777,336 rows in 10,268 row groups.
- Footer: 16,386,225 B, SHA-256 `e0a79a183bc73aae3c191c88dfc0256d30fe2fc1e8901d825d21b31dd4cfe08d`.
- Selection: 2,827 row groups (7185 to 10011) whose `year` statistics intersect 2018 to 2025. They hold 282,700,000 rows.
- Fetch: seven column chunks per row group, merged into 8,395 range spans totalling 513,982,337 B. The whole download is 533,731,805 B, about 11% of the object.
- License evidence: `v2026.12.0/pudl_parquet_datapackage.json`, SHA-256
  `cc7f821b6e6d306e35f1b6d988ee088787c824933732eb7803f4690c7ca804ed`. The package
  and the `core_epacems__hourly_emissions` resource both declare
  `{"name": "CC-BY-4.0", "path": "https://creativecommons.org/licenses/by/4.0"}`.
  The underlying EPA CAMPD data are US federal works. The bucket is anonymous and
  not requester-pays.

## Shape and conversion

- Decode: native Parquet DOUBLE `so2_mass_lbs`, decoded in pure stdlib by
  `scripts/cemspq.py`. That is the accepted `matspq.py` reader (Thrift compact,
  ZSTD, PLAIN/RLE_DICTIONARY, definition levels) plus INT64 statistics for
  row-group selection. Values are copied bit-exactly to little-endian float64.
  Only 20.54% of kept values are float32-exact, so float64 is the native width.
- Rows: keep `so2_mass_measurement_code == 'Measured'` with a non-null finite
  value. Null (non-operating) hours and the codes Substitute, LME, Measured and
  Substitute, and Other are excluded and counted.
- Unit-year policy, pre-declared, applied in order:
  - at least 1,000 kept hours
  - not constant
  - at least 50% of hours with heat input
  - median SO2/heat rate at least 0.01 lb/mmBtu, which excludes the Appendix D
    default-rate regime (pipeline gas, 0.0006 lb/mmBtu)
  - constant-rate persistence below 0.5, which excludes fuel-sampling calculation
  - no value covering 50% or more of hours
  - `lattice_0p1_share` at least 0.95 (added in repair 1)
- Record and ordering: one emissions-unit-year per sample, in
  `operating_datetime_utc` order. A duplicate timestamp is fatal.
- Not emitted:
  - `heat_content_mmbtu` is used only for classification.
  - `co2_mass_tons` and `nox_mass_lbs` are left out (single-series recipe).
  - `gross_load_mw` overlaps the accepted u16 recipe.

## Accepted output

- Unit-years seen: 33,374.
- Kept: 2,748 samples from 456 units at 253 plants.
- Dropped:
  - below 1,000 hours: 15,746
  - default-rate regime: 14,034
  - fine or mixed lattice: 768
  - constant-rate calculated: 74
  - constant: 4
- Samples per year: 2018 428, 2019 390, 2020 359, 2021 366, 2022 339,
  2023 300, 2024 284, 2025 282.
- Primary values: 16,936,278.
- Primary bytes: 135,490,224.
- Sample size: minimum 1,004, median 6,636, maximum 8,743 values.
- Values: from 0.0 to 91,524.9 lb/h; 135,858 exact zeros; per-sample zero share median 0.40%, maximum 26.3%.
- Lattice share per sample: minimum 0.9516, median 0.9976. Off-lattice values: 51,247 (0.30%), in runs with median 1, q99 4 and maximum 58 h.
- Aggregate decoded SHA-256 (samples concatenated in index order):
  `ca57960cf8d63675c05116798f42272a50b96d947533286bd26b73b8f9a0e39f`
- Strict v2: verdict OK.
  - Best ratio 5.77, top operation `zl.range_pack`, production gap +6.71%, mode share 3.1%.
  - Nearest family: `gtdb_archaea_iqtree_branch_length_f64` (fdist 0.196, d_bf 0.61, c_top3 0.61).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py staging/pudl_epacems_hourly_unit_so2_mass_lbs_f64`: PASS, no warnings.
- `bash verify.sh` (run by the judge): exit 0, `verify_ok samples=2748`,
  6m25s. This is an independent re-derivation with byte, SHA-256 and index
  comparison. build.sh and the scripts make no network calls; curl is used only
  in download.sh and discover.sh.
- Bytes:
  - Hand inspection of 13 samples: hex patterns are LE binary64, e.g. `0x405c39999999999a` = 112.9.
  - Scan of all 2,748 samples: lattice share recomputed with `round(x,1)==x`
    matches the index everywhere; off-lattice values all have at most 3 decimals.
  - No negatives, non-finite values or duplicate samples.
  - The high-repeat tail (up to 35%) is the low-emission plant 3982 at 2–4 lb/h on a 0.1-lb grid.
- Rights: I opened the pinned datapackage (SHA matches) and confirmed CC-BY-4.0 on
  the exact resource and path. No credentials in any script.
- Novelty:
  - `novelty.py --url` crashes (IPv6 parse error on a corpus URL, a tool bug).
    A manual manifest grep shows no other `core_epacems` user.
  - `--terms`: only an unrelated `uci_wine_quality` column.
  - `--type` / `--instrument`: 0 matches.
  - `--archive`: only `pudl_epamats` mercury.
- Disclosed boundaries:
  - Low-rate units near 0.01 lb/mmBtu (plants 384, 1122) are dropped by the fixed cutoff.
  - The lowest kept lattice share is 0.9516, against a fixed 0.95 cutoff.
  - A few short 0.001-lb blocks (at most 58 h, under 5% of any sample) remain in kept samples.
- Housekeeping: the pipeline ledger title for this candidate is stale. It still says
  "Reporting Year 2024" and mentions the 0.001 lattice and Appendix D. The manifest
  and README describe the realized output correctly.
