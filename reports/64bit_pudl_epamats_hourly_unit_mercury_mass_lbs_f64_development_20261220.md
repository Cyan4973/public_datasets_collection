# EPA MATS hourly unit mercury mass float64 development

## Outcome

Accepted `pudl_epamats_hourly_unit_mercury_mass_lbs_f64`. It is built from the pinned Catalyst Cooperative PUDL release v2026.12.0, table `core_epamats__hourly_emissions`.

The series is hourly stack mercury mass (`hg_mass_lbs`, pounds) from US coal- and oil-fired generating units. The measurements come from Hg CEMS and sorbent-trap monitoring under the EPA Mercury and Air Toxics Standards (40 CFR 63 Subpart UUUUU).

No local or downstream family carries stack mercury or air-toxics emission monitoring at any width. Two families are related:
- `epa_campd_hourly_unit_gross_load_mw_u16` has the same EPA unit-hour structure, but a different quantity and source files (Part 75 gross load).
- `pudl_ferc_eqr_energy_transaction_price_quantity_f64` uses the same archive, but a different table and domain.

Novelty is labelled `new_quantity`.

## Source and rights

- Object: `https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop/v2026.12.0/core_epamats__hourly_emissions.parquet`
  - 545,809,769 B, multipart ETag `09bb6ea51a8c1b2b53bcbbc6490f53ca-11`
  - written by Polars 2.2.0 with ZSTD
  - 39,778,440 rows in 398 row groups
- Pins (resources.tsv): footer length 1,161,444, footer SHA-256 `43ccc153…5a22`, needed chunk total 186,281,765 B.
- Fetched: footer + 6 column chunks per row group (2,388 ranges) + datapackage = 190,806,452 B. The object is never fetched whole.
- License: CC-BY-4.0.
  - The SHA-256-pinned `pudl_parquet_datapackage.json` declares it at package level and on the `core_epamats__hourly_emissions` resource.
  - The PUDL README states that "The PUDL data and documentation are published under the Creative Commons Attribution License v4.0".
  - The underlying EPA CAMPD MATS data are US federal works.
- Access: anonymous, not requester-pays, no credentials. The data are facility emissions reports with no personal data.

## Shape and conversion

**Natural record.** One EPA emissions unit (`plant_id_epa` + `emissions_unit_id_epa`) over one PUDL reporting `year`. Its kept hours are ordered by `operating_datetime_utc`.
- Units are never concatenated.
- 1,385 unit-years were stably re-sorted because they were not time-ordered in file order.
- A duplicate timestamp (the table's primary key) would be fatal; none occurred.

**Values.** Native Parquet DOUBLE, copied bit-exactly to little-endian float64.
- The decimal source values (5 to 10 significant digits) are essentially never float32-exact, so float64 is the native width.
- Decoder: pure stdlib (`matspq.py`, derived from the accepted `eqrpq.py`, with INT64 added). A synthetic self-test runs before download, build and verify.

**Regime policy.** Only hours with `hg_mass_measurement_code == 'Measured'` and a non-null value are kept: 24,374,669 rows. Full accounting by code:
- Excluded hours that have a value: `Startup or Shutdown` 369,345, `Manually Calculated` 181,500 (substitute values), null code 464,629.
- Skipped hours with no value: null code 13,338,013, `Unavailable` 1,034,785, `Measured` 15,189, `Startup or Shutdown` 310.

**Unit-year drops.**
- 474 with fewer than 1,000 kept hours (156,310 hours).
- 22 with one value covering at least 50% of hours (70,262 hours, listed in `ingest_stats.json`).
- 0 constant.

**Excluded columns.** Hg rate columns (derived ratios), `gross_load_mw` (overlaps the CAMPD recipe), heat content and HCl.

## Accepted output

| | |
|---|---|
| Unit-years seen | 4,956 |
| Primary samples | 4,460 (241 plants, 538 units) |
| Primary values | 24,148,097 |
| Primary bytes | 193,184,776 |
| Sample size (values) | min 1,004, median 5,689.5, max 8,690 |
| Coverage | 2015-01-01T07:00Z to 2026-10-01T06:00Z (2026 partial, through 2026-09-30) |
| Value range | -1.98288e-05 to 26.8308 lb/h (typical per-sample medians 1e-4 to 1e-3) |
| Zero share per sample | median 0%, p90 4.5%, p99 29%, max 48.7% |

Samples per year:

| 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 250 | 500 | 478 | 455 | 409 | 369 | 378 | 371 | 328 | 317 | 314 | 291 |

Strict v2 verdict is OK:
- best_bf 3.26, top op `zl.range_pack`, gap_pct 12.02
- nearest family `nrel_resstock2021_state_enduse_load_profiles_f64` at fdist 0.216 (d_bf 0.89, c_top3 0.93), not a clone
- no redundant series, sibling clones, fill warnings or interleave warnings

Known source characteristics, kept as reported:
- Four negative values.
- Plant 2451 unit 4 reports a sustained block of about 470 hours at about 25 lb/h in 2015 and 2016, roughly 1e5 times its median. This is most likely a source reporting error. It is unclipped, and the README's description of it as a "rare spike" understates it.
- About 2.7% of values (652,299) repeat across units of the same plant-year through common-stack apportionment. 103 of 4,256 same-plant-year pairs share more than 30% of their values, max 58.5%.

## Judge checks

1. **Gate.** `gate.py` PASS with no warnings.
2. **Verify.** `verify.sh` re-run by the judge: verify_ok with the totals above, exit 0. It independently re-derives every unit-year (flat arrays, counting sort, time argsort) and compares bytes and every index field.
3. **Network use.** `build.sh` and `verify.sh` use local chunks only: no network calls in the scripts, and build requires the download `.complete` stamp.
4. **Independent decode.** I decoded the hg chunks of row groups 0, 200 and 397 with the `zstd` CLI and hand-parsed RLE def levels plus PLAIN doubles. They are bit-identical to the recipe decoder. Row group 200 reproduces the scout's probe exactly (60,866 non-null, 1,071 zeros, 57,709 distinct, max 0.06936074).
5. **Bytes** (12 random samples and full-index scans with `struct`):
   - float32-exact nonzero values: 1 of 57,252
   - no duplicate sample hashes
   - largest single-value share 24%, always 0.0
   - per-sample median significant digits 4 to 8, a continuum
6. **Rights.** I opened the pinned datapackage locally (resource-level CC-BY-4.0, `hg_mass_lbs` described as "Mercury (Hg) emissions in pounds") and confirmed the PUDL README license statement.
7. **Novelty.**
   - `novelty.py` URL/terms: the only exact-path match is this staging recipe; same host only for `pudl_ferc_eqr`; no downstream hits.
   - `--type/--instrument/--archive`: 0 matches.
   - The run went through a `/tmp` wrapper because an unrelated corpus URL makes `normalize_url` raise `ValueError: Invalid IPv6 URL`. The tool should catch this.
