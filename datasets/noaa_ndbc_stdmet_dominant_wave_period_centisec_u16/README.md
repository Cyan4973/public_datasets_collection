# NOAA NDBC stdmet 2010-2018: dominant wave period (DPD) as uint16 centiseconds

One primary series, `dpd_dominant_wave_period_centisec_u16`: the DPD column of
NOAA NDBC historical standard meteorological ("stdmet") station-year files,
one sample per `<station>h<year>.txt.gz`, values in native file row order.

## Quantity and lattice

DPD is the period (s) of the frequency band with the most wave energy in the
NDBC onboard 47-band nondirectional spectrum. It is always 1/f_c for one band
centre f_c (0.02, 0.0325-0.0925 step 0.005, 0.10-0.35 step 0.01, 0.365-0.485
step 0.02 Hz, as listed in any `swden` header), written with two decimals and
rounded half up (1/0.32 = 3.125 is written `3.13`). That gives 47 possible
tokens, from 2.06 s to 30.77 s, plus 50.00 s for the 0.02 Hz band. The stored
value is the token without its decimal point (`10.81` becomes 1081), which is
the same as `round(float*100)`, packed as `<H`.

CDIP, IOOS and other partner wave systems publish DPD on other band sets
(for example 9.88, 10.53 or 3.12). A file is kept only if **every** non-missing DPD
token belongs to the 47-token set. One foreign token excludes the whole file;
there is no row-by-row filtering.

## Scope

- Source: https://www.ndbc.noaa.gov/data/historical/stdmet/ (U.S. Government
  public domain, NWS disclaimer https://www.weather.gov/disclaimer).
- Years 2010-2018 only. The accepted `noaa_ndbc_stdmet_historical` uses
  2019-2023 and the staging `noaa_ndbc_stdmet_wind_f64` uses 2022-2023, so no
  source file is shared. That recipe never emits DPD.
- Files: every listed `^[0-9]{2}0[0-9]{2}h201[0-8].txt.gz`, i.e. 5-digit ids
  whose third digit is 0 (NDBC WMO-block numbering). That is 1,487 of the 2,236
  five-digit station-years for those years, 286,562,875 bytes. The omitted
  xx1nn-xx8nn blocks are mostly CDIP and partner systems. Seven of them were
  probed (41110, 44100, 46114, 46224, 51201, 52200, 45161) and all are
  off-lattice. Partner stations inside the 0 block (e.g. 42099 CDIP, 45020) are
  removed by the lattice filter.
- `discover.sh` documents how `scripts/pinned_files_stdmet.tsv` was resolved:
  the directory listing, the regex, then HEAD requests for size and
  Last-Modified. It is not part of the download/build/verify contract.

## Missing values and exclusions

- `99.00` (exact token) is the missing code; the row is skipped for this series.
- Whole-file exclusions:
  - `header`: no `#YY MM DD hh mm` header, no unique DPD column, or no units line.
  - `row_shape`: a row's token count differs from the header, or there is a stray comment line.
  - `off_lattice`: a DPD token outside the 47-token set.
  - `short_record`: fewer than 1,000 values.
  - `degenerate`: fewer than 8 distinct values.

## Cadence

Most files have hourly rows. Some 2016-2018 files have 10-minute rows: wind is
reported every 10 minutes, while DPD stays hourly and the other rows carry
99.00. Some files have 30-minute wave records. The lattice and the generation
process are the same. The per-sample medians `row_step_minutes_median` and
`dpd_step_minutes_median` are in the index, and their tallies are in
`filtered/<id>/ingest_stats.json`.

## Scripts

- `download.sh`: curl with resume and stall limits. Checks size, gzip
  integrity and the `#YY` header (fatal if missing). A missing DPD column or
  an odd units line or first data row is only a warning, since build.sh decides
  those cases. Checks sha256 for the 10 probed files, and the file count and
  total byte count.
- `build.sh` runs `scripts/dpd_build.py`. It builds the lattice with Decimal
  half-up from the swden band strings.
- `verify.sh` runs `scripts/dpd_verify.py`. This is an independent
  re-derivation: an integer lattice `(2e6+f4)//(2 f4)`, a regex token parser,
  and the same decisions. It compares every byte, every index field, the
  exclusion reasons, the stats and the manifest totals, and rejects constant
  samples.

## Realized build (2026-12-23)

- 910 samples from 116 stations (92-107 per year), 6,330,626 values,
  12,661,252 bytes. Values per sample: 1,074 min, 8,145 median, 17,508 max.
  Distinct values per sample: 17-43. 4,075,462 rows dropped as `99.00`.
- 44 of the 47 levels occur, from 206 to 2353. The 26.67, 30.77 and 50.00 s
  bands never appear in kept files.
- Exclusions: 304 `off_lattice` across 66 stations, mostly CDIP or partner
  waveriders inside the NDBC numbering block (4409x, 41052/41053, 42099,
  4502x). 17 of them are near misses with under 5% foreign tokens, from
  mid-year system changes or a few NDBC `3.12` writes (42001h2015: 6 of 6,138
  values). Under the whole-file rule they are still dropped. 273
  `short_record` (254 have no DPD at all).
- Row step of kept samples: 60 min for 766, 10 min for 109, 30 min for 35.
  The median DPD step is 60 min for 889 samples and 30 min for 21.
- Strict v2 verdict is STRONG. The nearest family is Cassini CAPS ELS counts
  u16 (fdist 0.42), and no clone or sibling was found.

## Self-test (author phase)

The 19 probe files plus 6 synthetic files gave 9 samples and 65,135 values.
All 10 partner/CDIP probes were `off_lattice`, and 42361h2015 (no wave data)
was `short_record`. Each synthetic case hit its intended exclusion path.
Verify agreed with build, and a one-word tamper made verify fail.
