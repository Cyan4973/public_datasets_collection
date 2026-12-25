# epa_tri_basic_stack_air_release_lbs_f64

US EPA Toxics Release Inventory (TRI, EPCRA section 313) Basic Data Files,
national files for reporting years 1987-2024. The only primary series is
`53. 5.2 - STACK AIR`: one facility's annual stack (point-source) air release
of one listed chemical, in pounds, as reported on TRI Form R. Each value is
stored as little-endian IEEE-754 float64, with one sample per reporting year
(38 samples) in published row order.

EPA also lists a 2025 file with the same header. It is the newest
reporting year and the one most likely to be revised, so it is left out on
purpose to keep the screened 1987-2024 scope.

## Source

- Page: https://www.epa.gov/toxics-release-inventory-tri-program/tri-basic-data-files-calendar-years-1987-present
  ("Includes reporting forms processed as of: October 21, 2026", seen 2026-12-24)
- Files: `https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/<YEAR>_US/csv`
- License: EPA Data License page, https://edg.epa.gov/EPA_Data_License.html:
  "Unless otherwise specified, all data produced by the U.S EPA is by default
  in the public domain and is not subject to domestic copyright protection
  under 17 U.S.C. § 105." TRI data are public by statute.

## Server quirks (probed 2026-12-24)

- HEAD returns HTTP 500 while GET returns 200, so the scripts send no HEAD
  requests.
- Range is ignored and no Content-Length is sent. `curl -C -` therefore cannot
  resume a partial file. Each attempt deletes the `.part` and refetches the
  whole year (each file is tens of MB). Files that already passed
  validation are kept, so a re-run resumes year by year.
- Missing files return 404 with a JSON body (`{"error": "The full data
  download file does not exist ..."}`). `--fail` and the validator both
  reject it.
- Past years change when facilities revise submissions and EPA republishes.
  Size and sha256 are recorded in `downloads/<id>/observed_files.tsv` but are
  not fatal. Structure is validated instead (see the manifest).

## Selection

- All 127-column files share one header, pinned in `scripts/header.txt`. It
  was checked byte-identical in 1987, 1988, 1990, 1991, 1995, 2000, 2022,
  2024 and 2025. Columns are located by name.
- Kept rows have `50. FORM TYPE` = `R` and `51. UNIT OF MEASURE` = `Pounds`.
  - **Form A** rows (certification statements, from 1995 on) report no
    quantities. The Basic file prints `0.000` in every release column for
    them: in 2022, 9,151 of 9,151 Form A rows are all-zero. Keeping them would
    inject placeholder zeros, so they are excluded.
  - **Grams** rows hold dioxin and dioxin-like compounds, which use a
    different unit (814 rows in 2022). They are excluded.
- `52. 5.1 - FUGITIVE AIR` comes from the same forms and the same estimation
  practice. It is not emitted because it would likely be a sibling clone.
- Blank STACK AIR cells are counted and skipped, never written as 0. None
  were seen in 2022.
- Every kept value must be non-negative and printed with exactly 3 decimals.
  A year that breaks this fails the build.

## Realized output (build 2026-12-25)

- 38 samples, 2,887,758 values, 23,102,064 bytes. Per year: 64,626 values
  (1997) to 88,635 values (1989), median about 73k. Download is 2,535,894,963
  bytes over 38 CSVs.
- The pinned 127-column header was validated in every one of the 38 files
  (download.sh rejects any file whose header differs). No blank STACK AIR
  cell occurs on a kept row in any year, and every kept value is on the
  3-decimal lattice.
- Form A rows start in 1995 (6,912 in 1995, about 9-14k a year after that).
  Grams rows: 1-2 in 1998-1999, and about 700-1,340 a year from 2000 on, when
  the dioxin category was added.
- Exact zeros: 49% in 1987, falling to about 36-37% from 2000 on. Distinct
  values per year range from 9,697 to 14,946. Maximum: 110,000,000 lb (1989)
  down to 6,663,826 lb (2024).
- **Whole pounds before 2000.** All values in 1987-1999 are integers, and
  every one is exactly representable in float32. Fractional values first
  appear in reporting year 2000 (2.4% of values not exact in float32),
  the same year as EPA's PBT rule changes (that this explains the shift is
  inferred, not confirmed from EPA documentation). They rise
  to 24.4% in 2024 (22.3% in 2022). Over the whole series, 9.8% of values
  need float64. So the f64 width is required by the 2000-2024 samples, while
  the 13 samples from 1987-1999 are integer-valued f64.
- **Range-code convention change, 1987-1989 vs 1990 on.** In 1987-1989 the
  low Form R range codes were A = 1-499 and B = 500-999, printed as 250 and
  750. 250 is 13.5-14.6% of values and 5 only 0.2-0.4%. From 1990 the code
  becomes A = 1-10, B = 11-499, C = 500-999, printed as 5, 250 and 750.
  5 jumps to 6.7% and 250 falls to 11.1%. Both conventions are kept as
  published, because they are the values EPA reports. No per-year rescaling
  is applied.
- The most common values in 2022 are 0, 5, 1, 250, 0.1, 2, 3, 4, 0.01 and
  0.001: range codes and round-number estimates. Exact counts are in
  `filtered/<id>/build_stats.json` and the index.

## Scripts

- `download.sh`: curl each year's national CSV, then validate it with
  `scripts/tri.py validate`. Checks: pinned header, 127 fields per record,
  YEAR matches, FORM TYPE and UNIT vocabulary, at least 40,000 records,
  trailing newline, and not JSON/HTML.
- `build.sh`: `scripts/tri.py build`, local files only.
- `verify.sh`: `scripts/verify_tri.py`. An independent re-derivation with
  csv.DictReader and decimal.Decimal (lattice and milli-pound round trip).
  Requires byte-exact sample equality, checks the index and the manifest
  totals, and rejects degenerate years.
