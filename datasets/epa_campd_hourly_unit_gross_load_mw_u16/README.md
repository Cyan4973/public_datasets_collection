# EPA CAMPD hourly unit gross load (integer MW), 2023, uint16

Hourly gross electrical output of individual US fossil-fuel generating units
(coal and gas boilers, combustion turbines, combined-cycle units), reported to the US
EPA under 40 CFR Part 75 and published in the Clean Air Markets Program Data
(CAMPD) hourly emissions bulk files. One sample is one generating unit
(Facility ID + Unit ID) over the calendar year 2023: 8,760 hourly integer-MW
values in Date/Hour order, stored as little-endian uint16.

- Source: <https://campd.epa.gov/data/bulk-data-files>, direct anonymous URLs
  `https://api.epa.gov/easey/bulk-files/emissions/hourly/state/emissions-hourly-2023-<st>.csv`
  (the listing API needs a key and is not used).
- License: public domain. The EPA Data License page
  (<https://edg.epa.gov/EPA_Data_License.html>) says: "Unless otherwise specified, all data
  produced by the U.S EPA is by default in the public domain and is not subject
  to domestic copyright protection under 17 U.S.C. § 105." Plant operators report the values to EPA
  under Part 75, and EPA publishes them. Clean Air Act emission data are public by statute
  (§114(c)).
- Scope: 29 pinned 2023 state files, about 2.26 GB: AR AZ CO CT DE IA ID LA MA
  MD ME MN MS MT ND NE NH NM NV OK OR RI SC SD UT VT WA WV WY. The national
  2023 set is 7.87 GB, which exceeds the 5 GB per-candidate download cap. The subset skips the
  largest files (TX 834 MB down to AL 187 MB), the tiny AK/DC/PR files and
  files reissued after 2025-08 (GA, KS, NY, VA). HI returned 403. The
  HEAD inventory of every 2023 state file at authoring is
  `scripts/heads_2023_all_states_20261216.tsv`.
- Pinning: `sources.tsv` lists the size, S3 multipart ETag and Last-Modified date for each file.
  `scripts/validate_download.py` recomputes the multipart ETag locally (the MD5
  of the concatenated MD5s of 5 MiB parts, verified against EPA's ETag on the VT
  file) and checks the exact 32-column header, plus State/Date/Hour on every row.
  A reissued file fails validation, and `sources.tsv` must then be re-pinned.

## CSV layout

The header (pinned) starts with
`"State","Facility Name","Facility ID","Unit ID","Associated Stacks","Date","Hour","Operating Time","Gross Load (MW)",...`.
Columns are selected by header name. Rows are sorted by unit, then date and hour,
but the scripts do not rely on that order. Only `Gross Load (MW)` is emitted. Steam load,
SO2/CO2/NOx mass and rate, heat input, indicator columns and fuel/control
descriptors stay out of the payload. Unit type and primary fuel are copied into
the index as metadata.

## Policy (build and the independent verifier agree; fixed before the first build)

Gross-load cell classification:

| cell | Operating Time | value |
|---|---|---|
| ASCII digits, <= 65535 | any | that integer MW |
| blank | blank or 0 | 0 MW (unit offline) |
| blank | > 0 | missing |
| anything else (decimal, sign, > 65535) | any | invalid |

Duplicate (unit, Date, Hour) rows, such as a unit listed under several stacks, count once
when their classified values are identical. If they differ, that is a conflict.

A unit-year is dropped if any of the following holds (reasons are counted in
`filtered/<id>/build_summary.json`):

1. any invalid cell;
2. any conflicting duplicate hour;
3. not all 8,760 hours of 2023 are present (partial-year units);
4. missing hours exceed 1% of its operating hours. This covers steam-only
   cogeneration units that report `Steam Load` instead of gross load, and
   standby CTs that never report MW. Otherwise the few missing hours are
   omitted rather than imputed, and the index records `omitted_missing_hours`;
5. fewer than 1,000 values;
6. the most common value covers more than 75% of values. This is the
   **pre-declared activity filter**: it removes units that operated
   less than about 25% of the hours (pure standby peakers whose year is almost all
   zeros) and flat-lined series. It also keeps every sample under the
   gate's 80% fill threshold;
7. fewer than 16 distinct values;
8. byte-identical to an earlier kept sample (in state, Facility ID, Unit ID order).

Gross load reported while Operating Time is 0 is kept as reported, and those hours are counted.

Probe evidence (2026-12-16): 400 KB mid-file chunks of all 29 states showed
integer gross load only, no value above 65535, and no duplicate hours. The full VT
file showed one boiler with 4,118 operating hours (kept) and four peaker CTs with 37 to 53
operating hours and blank load (dropped under rule 4). A WV CFB coal-refuse unit
(Grant Town) reports Steam Load with blank gross load while operating, so rule 4
drops it.

## Homogeneity

The series covers one quantity (unit gross MW), one integer-MW lattice and one Part 75
DAHS reporting process, for one year. Baseload coal, cycling combined-cycle
and mid-merit gas units differ in level and capacity factor, but they are all the same
dispatch-power quantity at hourly resolution. Peakers that are mostly idle fall out under rule 6.
Units range from a few MW to roughly 1,300 MW, all inside uint16.

## Outputs

- `samples/<id>/epa_campd_unit_gross_load_mw_u16/<ST>_<FacilityID>_<UnitID>.bin`.
  Unit-ID characters outside `[A-Za-z0-9-]` are escaped as `_XX` hex.
- `index/<id>/samples.jsonl`: the standard fields plus state, facility,
  unit ID, unit type, primary fuel, operating hours, omitted hours, zero-MW
  hours, mode share, distinct values, min, max and sha256.
- `filtered/<id>/build_summary.json`: per-state counts, drop reasons, the list of
  dropped unit-years and totals.

## Scripts

- `download.sh`: resumable curl (`-C -`, speed-limit stall detection) of the 29
  files into `downloads/<id>/`, followed by validation. Writes `logs/<id>/observed_sources.tsv`.
- `build.sh` → `scripts/campd_build.py` (local files only).
- `verify.sh` → `scripts/campd_verify.py`, a separate parser (csv.DictReader,
  datetime keys). It re-derives and byte-compares every sample and checks the sample set,
  index, manifest totals, degeneracy and payload distinctness.

## Realized output (build 2026-12-16)

- 1,175 unit-years parsed, 566 kept: 566 samples x 8,760 values, 4,958,160 uint16
  values, 9,916,320 bytes. No kept sample has omitted hours (every kept unit-year
  is the full 8,760-hour lattice).
- Drop reasons: dominant_value (rule 6, activity filter) 498, incomplete_year 70,
  gross_load_not_reported 41. None were dropped for invalid cells, conflicts,
  too_short, few_distinct or duplicate_payload.
- Totals over all units: 0 invalid cells (no decimal, sign or value above 65535 in any
  of the 29 states), 0 duplicate (unit, date, hour) rows, 0 hours with load reported
  while Operating Time was 0. 167,857 missing hours (blank load while operating), all in
  dropped unit-years.
- Kept unit types: combined cycle 312, dry-bottom wall-fired 90, CT 70,
  tangentially fired 67, other boilers 27. Primary fuel: pipeline natural gas 394,
  coal 134, natural gas 30, other 8.
- 0 MW share over all kept values is 33.0%. The median per-sample mode share is 0.30
  and the maximum is 0.748. Per-sample maxima range from 18 MW to 1,432 MW.
- Strict v2 (`zlsim.py gate`, run by the builder): verdict STRONG. Nearest family
  fdist 0.427, best_bf 6.48, top op `zl.range_pack`, production gap +0.54%.
  No fill, sibling or redundancy warnings.

## Extraction ratio

About 2 bytes are kept per roughly 220-byte CSV row. Dropped unit-years bring the
overall kept/downloaded ratio to 0.44% (9.9 MB from 2.26 GB). The kept signal is raw
per-unit hourly measurements, not an aggregate. No leaner anonymous source
exists, because the per-column CAMPD API requires an api.data.gov key.
