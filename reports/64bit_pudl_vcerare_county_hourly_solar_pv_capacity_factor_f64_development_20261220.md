# PUDL VCE RARE county hourly solar-PV capacity factor float64 development

## Outcome

Accepted `pudl_vcerare_county_hourly_solar_pv_capacity_factor_f64`, built from the immutable Catalyst Cooperative PUDL release v2026.12.0.

The series is the modelled hourly available capacity factor of a utility solar-PV plant: fixed axis, tilted at latitude, DC output. Vibrant Clean Energy (VCE) derives it from NOAA HRRR forecast hour 2 surface fields through a non-linear I-V curve model, then averages it over the HRRR 3 km cells of each contiguous-US county or Great Lake portion. The result is dimensionless (fraction of nameplate) with a diurnal shape: exact zeros at night and full-mantissa doubles in daylight.

This is a new quantity in the local corpus: normalized PV power output, not irradiance. Adjacent families are `oedi_inspire_agrivoltaic_ground_irradiance_f64` (simulated W/m² ground irradiance), `oedi_pvdaq_simon_solar_string_dc_current_f64` (measured string current) and `nrel_nsrdb_vietnam_2016_hourly_ghi_i16`. It shares a host with, but is unrelated to, `pudl_epamats_hourly_unit_mercury_mass_lbs_f64` and `pudl_ferc_eqr_energy_transaction_price_quantity_f64`, which are other PUDL tables.

## Source and rights

- Object: `s3://pudl.catalyst.coop/v2026.12.0/out_vcerare__hourly_available_capacity_factor.parquet` (anonymous HTTPS, not requester-pays)
- Size: 3,960,276,429 B
- Multipart ETag: `6663b1e42cf5b3eb6fdacd698a67eef5-76`
- Written by: Polars 2.2.0, ZSTD
- Footer: 3,224,753 B, SHA-256 `5836623e…fde7`
- Rows: 300,161,400 in 3,002 row groups, report years 2014–2024
- License evidence: `v2026.12.0/pudl_parquet_datapackage.json`, SHA-256 `cc7f821b6e6d306e35f1b6d988ee088787c824933732eb7803f4690c7ca804ed`
- License: CC-BY-4.0

The pinned datapackage declares CC-BY-4.0 at package level and on this resource. The resource description says: "The data in this table were produced by Vibrant Clean Energy, and are licensed to the public under the Creative Commons Attribution 4.0 International license (CC-BY-4.0)." The PUDL VCE RARE data-source page says the same. Attribution goes to Vibrant Clean Energy (RARE Power Dataset) and to Catalyst Cooperative (PUDL).

## Shape and conversion

Each natural record is one place-year: `(state, place_name)` for report year 2023, as 8,760 hourly values in `hour_of_year` order (PUDL drops 31 December in leap years).

Acquisition:
- `download.sh` range-fetches the footer.
- It selects the 274 row groups (2455–2728) whose `report_year` statistics cover 2023.
- It fetches only six column chunks per row group: 1,644 ranges, 118,664,209 B. Every range must carry the pinned ETag and object size.

Decoding uses the pure-stdlib Parquet/ZSTD reader copied unchanged from the accepted `pudl_epamats` recipe. Each solar chunk is one PLAIN DATA_PAGE v1 of native DOUBLE values; the key columns are dictionary plus RLE_DICTIONARY v1 pages. Values are copied bit-exactly to little-endian float64.

Excluded columns:
- Onshore wind: a different regime.
- Offshore wind: mostly zero inland.
- Latitude/longitude: constant per place.
- `datetime_utc`: redundant with `hour_of_year`.

Policy:
- A place-year with any null, NaN, infinite or negative value, a constant profile, or one value covering ≥80% of hours is dropped whole.
- Exact duplicate profiles would be deduplicated (none occurred).
- Values above 1, which PUDL documents as below 1.1, are kept.

## Accepted output

- Row groups decoded: 274 (2 straddling year boundaries; 112,600 rows of other years filtered out)
- 2023 rows: 27,287,400
- Place-years found: 3,115 (11 without FIPS, i.e. lake portions)
- Dropped as constant: 12. Every hour is exactly 0.0: Lake Michigan (IN), Keweenaw MI and ten small VA independent cities.
- Dropped for nulls, invalid values, a dominant value or duplication: 0 each
- Primary samples: 3,103
- Primary values: 27,182,280
- Primary bytes: 217,458,240
- Values per sample: 8,760, fixed
- Zero share: 47.3% median, 48.2% maximum per sample
- Values above 1: 7 (max 1.0091168809649127)
- Strict v2: OK. Own best_bf 2.226 (top op `zl.sparse_num`), production gap −0.28%. Nearest family is `cdaweb_msl_rad_l2_let_neutral_histogram_f64` (fdist 0.217, d_bf 0.40). InSPIRE is at fdist 0.493. No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- `gate.py` PASS with no warnings.
- My own `verify.sh` run passed: verify_ok, 3,103 samples, 27,182,280 values, 217,458,240 B. build.sh and verify.sh read only local files.
- `vcepq.py` and its selftest are identical to the accepted `pudl_epamats` copies except for the docstring and module name.
- Independent decode without vcepq: I zstd-decompressed the raw solar chunks of row groups 2456, 2600 and 2727, skipped the 4-byte definition levels and unpacked 100,000 doubles each. Windows at five offsets per chunk all match emitted samples at aligned offsets.
- Bytes:
  - Annual mean CF is 0.149–0.246 across samples.
  - Daylight hours are consistent with UTC and the counties' longitudes.
  - None of the 147,809 sampled nonzero values is float32-exact, so float64 is the honest width.
  - The longest zero run anywhere is 16 h (a northern winter night); no ≥24 h runs, so no missing data is hidden as zeros.
  - No adjacent pair shares an equal nonzero value. The closest pair, Bossier/Caddo LA, has a maximum hourly difference of 0.21.
  - No profiles are identical after rounding to 2 decimals.
  - Multi-state lake portions are distinct.
- Rights: I read the license text in the pinned datapackage and on the PUDL docs page. No credentials appear in any script, and there is no personal data.
- Novelty: `novelty.py` crashed on a malformed URL in another recipe, so I ran a patched copy from /tmp that catches the exception.
  - URL and term matches: only the shared PUDL host (other tables) and the HRRR CAPE u16 family.
  - Breadth-key lookups: 0/0/0.
  - Downstream: no solar-power or capacity-factor family.

## Caveats

- These are model outputs (HRRR plus the VCE power model), not measurements.
- Only report year 2023 is collected. All 11 years would exceed the 1 GB cap.
- The README's explanation of the all-zero places (unmapped HRRR cells) is the builder's guess, and the README says so. Those places are excluded anyway.
