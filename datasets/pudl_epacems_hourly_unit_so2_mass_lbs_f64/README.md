# pudl_epacems_hourly_unit_so2_mass_lbs_f64

This recipe collects US EPA Part 75 continuous-emissions-monitoring (CEMS) hourly
emissions, as published by Catalyst Cooperative's PUDL project (CC-BY-4.0). The
series is **so2_mass_lbs**: the pounds of sulfur dioxide emitted at the stack in
each operating hour of a fossil-fuel electric generating unit. Each sample is one
EPA emissions unit (`plant_id_epa` + `emissions_unit_id_epa`) over one reporting
`year` (2018 to 2025). It holds the unit's hours with measurement code `Measured`, in
`operating_datetime_utc` order. Only unit-years in the monitored-SO2 regime that report on the
0.1-lb lattice are kept (see the policy below). Values are native Parquet DOUBLE, copied bit-exactly to
little-endian float64.

## Source

- Object: `https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop/v2026.12.0/core_epacems__hourly_emissions.parquet`.
  The bucket is anonymous and not requester-pays, and the release prefix is versioned. The object is
  4,883,852,052 B with multipart ETag `b3f039c0c5e90c82af14004eacc105b8-94`, last modified 2026-12-09.
  It was written by Polars 2.2.0 with ZSTD and holds 1,026,777,336 rows in 10,268 row groups of
  100,000 rows. The file is ordered by reporting year, then quarter, then state and plant, so a
  unit-year spans four quarterly blocks.
- `resources.tsv` pins the key, size, ETag, footer length (16,386,225 B), footer SHA-256, row and
  row-group counts, the year range, the 2,827 selected row groups (282,700,000 rows), and the
  8,395 byte spans (513,982,337 B). `discover.sh` re-resolves it (`RELEASE=...`).
- License: `v2026.12.0/pudl_parquet_datapackage.json` (SHA-256 pinned; the same object the accepted
  `pudl_epamats_hourly_unit_mercury_mass_lbs_f64` recipe pins) names CC-BY-4.0 at package level and on
  `core_epacems__hourly_emissions`: `"licenses": [{"name": "CC-BY-4.0", "title": "Creative Commons
  Attribution 4.0", "path": "https://creativecommons.org/licenses/by/4.0"}]`. The PUDL README says: "The
  PUDL data and documentation are published under the Creative Commons Attribution License v4.0
  (CC-BY-4.0)." The underlying EPA CAMPD data are US federal works. `download.sh` re-checks the license
  entries, the resource path, the primary key, the types of the seven used fields and the
  `so2_mass_measurement_code` enum.

## Acquisition (`download.sh`)

Row groups are selected using the footer's INT64 statistics for the `year` column: a row group is
kept if its min..max overlaps 2018..2025, giving row groups 7185 to 10011. The footer check requires
that row groups are ordered by year. Two of the selected row groups straddle a year boundary
(2017/2018 and 2025/2026), and their rows are filtered one by one on `year`.

Only seven column chunks are fetched per selected row group: `plant_id_epa`, `emissions_unit_id_epa`,
`year`, `operating_datetime_utc`, `so2_mass_lbs`, `so2_mass_measurement_code` and
`heat_content_mmbtu`. Chunks less than 16 KiB apart are merged into one range. This gives
3 spans per row group, or 8,395 ranges totalling 513,982,337 B: 511,342,893 B of needed chunks plus
about 2.6 MB of small unneeded chunks between them (`state`, `plant_id_eia`). Adding the
16,386,233 B footer and the 3.36 MB datapackage, the total download is **533,731,805 B**, about 11%
of the object. `heat_content_mmbtu` makes up 270 MB of that. It is used only for the unit-year
classification and is not emitted.

Spans are fetched in batches of 100 transfers per curl process (curl `--config` blocks with
per-transfer `--dump-header`). This reuses connections, and each transfer has a 120 s stall limit
and 5 retries. `scripts/cems.py accept` checks every response: it must be a 206 with the pinned
ETag, a `Content-Range` of exactly `start-end/4883852052`, and the exact span length. Bad parts are
deleted and fetched again in the next round, for up to 6 rounds, and re-runs resume.
A one-byte range probe checks the ETag and object size before any span is fetched. When all spans
are present, `scripts/cems.py check` decodes every chunk and checks row counts, the reporting years
present, and the expected scale. Only then is `.complete` written.

## Decode

`scripts/cemspq.py` is the accepted `pudl_epamats` `matspq.py` pure-stdlib Parquet reader (Thrift
compact, ZSTD via Python 3.14 `compression.zstd`, PLAIN/RLE_DICTIONARY, RLE/bit-packed definition
levels, v1/v2 data pages, INT64/DOUBLE/BYTE_ARRAY). It adds the INT64 column statistics needed to
select row groups. `scripts/selftest_cemspq.py` builds synthetic chunks and footers, including
year statistics in both the `min_value/max_value` and the deprecated `min/max` Thrift fields, and
checks that corrupted chunks are rejected. It runs before every download, build and verify.

## Record and policy

The row and unit-year policies below were fixed from the probe, before the full download. The one
exception is the 0.1-lb lattice rule, added at the judge's request in repair 1.

- Record: `(plant_id_epa, emissions_unit_id_epa, year)`, where `year` is PUDL's reporting year. Rows are
  ordered by `operating_datetime_utc`. Units are never joined together. A duplicate timestamp (the
  table's primary key) is fatal.
- Rows: keep `so2_mass_measurement_code == 'Measured'` with a non-null, finite `so2_mass_lbs`. Hours with
  a null value (non-operating, about 2/3 of rows) are skipped. Non-null hours with the codes
  `Measured and Substitute`, `Substitute`, `LME`, `Other` or `Calculated` are excluded as other reporting regimes.
  In 16 probe row groups from 2024 (1.6 M rows), the non-null codes were: `Measured` 519,368,
  `Measured and Substitute` 3,529, `Substitute` 2,382, `LME` 1,687 and `Other` 221.
- **Why the code filter is not enough.** The probe showed that gas-fired units reporting SO2 under the
  Part 75 Appendix D default rate also carry the code `Measured` in this table. Their hourly SO2 is
  exactly 0.0006 lb/mmBtu (the pipeline natural-gas default) × heat input, giving tiny values with
  three decimals. That is a second generation process, so it is excluded by unit-year using the SO2
  rate rather than bundled in:
  - `low_so2_rate_default_regime`: the median of `so2_mass_lbs / heat_content_mmbtu` over hours with heat
    input above 0 is below 0.01 lb/mmBtu. In the probe, 239 of the unit-years with a constant ratio
    had a median of exactly 0.0006.
  - `constant_rate_calculated`: the constant-rate persistence is at least 0.5. Persistence is the share of
    consecutive heat-input hours where `|so2[i+1] - so2[i]/heat[i]*heat[i+1]| <= 0.06 + 0.002*so2[i+1]`.
    A high share marks fuel-sampling calculation (Appendix D oil and gas with a sulfur content). In the probe
    it caught units such as plant 26 units 1 and 2 (rate 0.0108, persistence 0.54) and plant 1004 CTG1/2.
    Unit-years with an SO2 CEMS had persistence of 0 to 0.2.
  - `insufficient_heat_input`: fewer than 50% of the kept hours have heat input above 0, so the
    rate cannot be classified.
- `fine_or_mixed_reporting_lattice` (added in repair 1, applied last): `lattice_0p1_share`, the share of
  kept values `x` with Python's correctly rounded `round(x, 1) == x`, is below 0.95. The index stores
  `lattice_0p1_share` for every sample; verify recomputes it independently (shortest round-trip decimal
  string, `Decimal(repr(x))` exponent >= -1, checked against `round` on 600k synthetic values with no
  mismatch) and compares it within 1e-12. Examples in `ingest_stats.json` record the share and the
  longest consecutive run of off-lattice values.
- Unit-years are also dropped when they have fewer than 1,000 kept hours, a constant value, or one
  value covering at least 50% of the hours. `ingest_stats.json` counts each case, with up to 400
  examples per classification reason (rate, persistence, median value). verify also rejects any
  sample that is at least 50% zeros.
- Hours without heat input stay in a kept sample. Heat input is only used to classify the unit-year.
- Not emitted: `co2_mass_tons` and `nox_mass_lbs` (this is a single-series recipe; CO2 is mostly a 0.1-ton
  lattice and would need its own sibling check), `gross_load_mw` (overlaps
  `epa_campd_hourly_unit_gross_load_mw_u16`), `heat_content_mmbtu`, `steam_load_lbs` and `operating_time_hours`.
- Years: the eight complete reporting years 2018 to 2025. This caps a population of roughly 30
  years at about 100 to 200 MB of output. 2026 is partial in this release.

## Reporting lattice

In this table, SO2 CEMS units report `so2_mass_lbs` on a 0.1-lb lattice (one decimal). A minority
of unit-years that pass the regime rules report on a 0.001-lb lattice instead: either for the
whole year (for example every TVA Kingston 3407 and Shawnee 1379 unit) or in alternating contiguous
blocks of about 40 to 600 hours within one unit-year (for example 2022_p1012_u2, 2021_p1364_u1 and
2018_p1355_u3). That is a second value process (a different reporting precision, probably
common-stack apportionment or DAHS settings, not established), so the series keeps one lattice. The
768 unit-years with `lattice_0p1_share < 0.95` are dropped, and no second 0.001-lb series is emitted.
That population is small and internally mixed: of the 400 recorded examples, 43 are at most 2% on the
0.1 lattice, and the median share is 0.10.

In the kept samples the residual 3-decimal values are rare (51,247 of 16,936,278 values, 0.30%) and
come in short runs. The longest off-lattice run per sample has a median of 2 and a q99 of 7
consecutive hours (maximum 58), and 10 samples have none. Over all runs, the median is 1 and the q99
is 4. This is consistent with partial operating hours: a 1-decimal lb/h rate multiplied by a
fractional operating time. The minimum kept share is 0.9516 and the median is 0.9976.

## Probe evidence (2026-12-23, scratch only)

- The 16 row groups from 2024 (9329 to 9340 and 9500 to 9503) were decoded with the recipe code through a
  harness limited to those row groups. Of their unit-years, 317 were below 500 hours, 181 were in the
  default-rate regime, 5 were constant-rate calculated, and 81 were kept (partial quarters).
  The kept values were 15.1% float32-exact; the rest are decimals such as 736.1, 1491.735 and 0.112,
  which justifies float64. Zero share per sample: median 0.05%, maximum 4.7%. Kept values
  range from 0 to 11,491 lb/h.
- Early Strict v2 run (`tools/autocollect/zlsim.py gate`) on 86 partial unit-years from the probe:
  verdict **OK**, not redundant. The nearest family was `tr_ood:galileo_inav_delta_n_rad_per_s_f64`
  (fdist 0.137, but d_bf 0.077 and c_top3 0.31, so not a clone). Next came the
  `bkg_igs_galileo_broadcast_ephemeris` family (0.147) and `nasa_power_solar_allsky_sw_down_f64`
  (0.18). The accepted `pudl_epamats_hourly_unit_mercury_mass_lbs_f64` was not among the nearest
  families. `epa_campd_hourly_unit_gross_load_mw_u16` has a different width (16-bit), so Strict v2
  does not compare it. The probe's own best ratio was 3.68 with top operation `zl.range_pack`, and
  the production gap was +10.7%.
- An end-to-end test of `download.sh`, `build.sh` and `verify.sh` ran on a copy limited to 4 row groups
  (`DATA_DIR` under `/tmp`). It covered resume after a deleted or truncated span, the cache hit, and
  `accept` rejecting a bad ETag, a short body and a missing response. verify rejected a flipped sample
  byte and a stray sample file.

## Output

- `samples/<id>/so2_mass_lbs/<year>_p<plant>_u<unit>.f64`: raw little-endian float64. Unit-id bytes
  outside `[A-Za-z0-9-]` are written as `~XX`, so `**10A` becomes `~2A~2A10A`.
- `index/<id>/samples.jsonl` has one row per sample: plant, unit, year, first and last UTC hour, the
  per-unit-year drop counts, `heat_hours`, `median_so2_rate_lb_per_mmbtu`, `constant_rate_persistence`,
  `lattice_0p1_share`, the zero count, the stored-float64 min/max and the SHA-256.
- `filtered/<id>/ingest_stats.json` has row counts by code, drop counts by reason with examples, per-year
  totals, the float32-exact fraction and decode page statistics.

Realized scope (full build after repair 1, 2026-12-23): **2,748 samples, 16,936,278 values,
135,490,224 B** (median 6,636 values per sample). Per year: 2018 428, 2019 390, 2020 359, 2021 366,
2022 339, 2023 300, 2024 284, 2025 282. The fleet shrinks as coal units retire. These figures match
the judge's independent measurement on the same download exactly. The first build, before the
lattice rule, had 3,516 samples and 166,673,576 B.

- Rows in the 2,827 selected row groups: 282,700,000. Of these, 13,840 fall outside 2018–2025
  (in the straddling row groups) and 190,572,012 have a null SO2 value. Non-null rows by code:
  `Measured` 89,310,357, `LME` 1,486,738, `Substitute` 754,836, `Measured and Substitute` 542,445 and
  `Other` 19,772. There were no negative or non-finite kept values.
- Unit-years: 33,374 in total, 2,748 kept. Dropped: 15,746 below 1,000 hours, 14,034 in the
  low-rate default regime, 74 constant-rate calculated, 4 constant, 768 on a fine or mixed reporting
  lattice, 0 dominant-value and 0 with insufficient heat input. Of the 400 low-rate examples
  recorded, 356 have a median rate of exactly 0.0006 lb/mmBtu (the pipeline-gas default).
- Boundary cases, disclosed: 14 of the 400 low-rate examples have a persistence below 0.5 and rates
  of 0.005 to 0.009. These look like heavily scrubbed units with a real SO2 CEMS, for example plant
  384 units 71/72/81/82 and plant 1122 unit 8 in 2018. They are dropped by the fixed 0.01 cutoff,
  and the same unit can fall on either side of it in different years (plant 1122 unit 8 is kept in
  2021 and 2022). Plant 26 units 1–4 (gas-converted, low rate, near the persistence cutoff) now all
  drop by the lattice rule (shares 0.20 to 0.48). The highest persistence among kept samples is now
  0.410 (it was 0.488). The kept median rate ranges from 0.01 to about 4 lb/mmBtu.
- 20.54% of kept values are float32-exact (it was 17.55% before the lattice rule), so float64 is
  still the native, non-widened width. Zero share per sample: median 0.40%, maximum 26.3%.
- Strict v2 / zlsim gate on the repaired output: verdict **OK**, with no redundant series and no
  sibling clones. Best ratio 5.77 (it was 4.68 before the lattice rule), top operation
  `zl.range_pack`, production gap +6.7%, mode share 3.1%. The nearest family is
  `gtdb_archaea_iqtree_branch_length_f64` (fdist 0.196, d_bf 0.61, c_top3 0.61). Next come the
  polymarket LOB level sizes (0.206) and CEPII BACI trade value (0.259). Neither the accepted
  `pudl_epamats_hourly_unit_mercury_mass_lbs_f64` nor any other EPA family is among the nearest.
  `gate.py` passes with no warnings.
## Scripts

| script | role |
|---|---|
| `discover.sh` | maintenance: re-resolve `resources.tsv` (HEAD + footer ranges) |
| `download.sh` | license evidence, pinned footer, batched span ranges with per-response pin checks, full decode validation |
| `build.sh` | local decode, filter, unit-year grouping and classification, sample/index/stats emission |
| `verify.sh` | independent re-derivation (per-row walk, counting sort, time argsort, statistics.median), byte/index/manifest/floor checks |
