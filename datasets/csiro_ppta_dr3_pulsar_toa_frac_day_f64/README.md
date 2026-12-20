# PPTA DR3 millisecond-pulsar times of arrival: fractional day (float64)

Source: Parkes Pulsar Timing Array Third Data Release (Zic et al. 2023), CSIRO
Data Access Portal collection csiro:59374 (part 1 of 2, API collection 59423),
doi:10.25919/j4xr-wp05. Licence: CC BY-SA 4.0 (stated in the DAP collection
JSON and re-checked by `download.sh`).

## Material

PPTA times the pulses of 31 millisecond pulsars (in this release's `all/` tim
files) with the Murriyang 64-m telescope. Each observation is split into
sub-bands, and each sub-band profile is cross-correlated with a template to give
one time of arrival (TOA). The release's combined per-pulsar TEMPO2 FORMAT 1
files `ppta_dr3/toas_and_parameters/all/<PSR>.tim` cover 2004-02 to 2022-03
across the PDFB/CASPSR and UWL/Medusa backends. A TOA line reads:

```
<archive filename> <freq MHz> <MJD NNNNN.fffffffffffffffff> <err us> pks -fe ... -be ... (flags)
```

## Series

| series | role | type | content |
|---|---|---|---|
| `toa_frac_day_f64` | primary | float64 LE | fractional-day digits of each TOA MJD, rounded once to binary64 |
| `toa_mjd_int_i32` | auxiliary | int32 LE | integer MJD of each TOA (alignment) |

One sample per pulsar file, values in source line order (sub-band TOAs of one
observation stay adjacent). Nothing is sorted, deduplicated or filtered.

### Why the fractional day is the primary

The TOA is a precise measurement: a single binary64 MJD has an ulp of 2^-37 day
(about 0.63 us) at MJD 58000, larger than the 0.06-0.3 us uncertainties of the
best PPTA pulsars. Timing packages therefore keep TOAs as a two-part day
(astropy `Time` / PINT: `jd1`+`jd2` double pairs; TEMPO2: long double). The
primary series is the fractional member of that pair, as written in the source
with 17 decimals (about 1 ps). It is the measured value itself, not a calendar
decomposition. The binary64 rounding keeps a resolution of at most 1.1e-16 day
(about 10 ps). The conversion is **not exact**: each 17-digit decimal goes to
the nearest double, and `verify.sh` proves that rounding with exact rational
arithmetic.

Frequency and uncertainty columns are not emitted. They are short decimals
(8 and 5 places) that would only be widened copies.

## Scope

- 31 `.tim` files, 43,833,596 bytes total. File IDs, sizes, sha256 and TOA
  counts are pinned in `scripts/tim_files.tsv`.
- `dr2/` and `uwl/` tim files are subsets of `all/` (per the release README)
  and are excluded.
- Part 2 of the release (csiro:59381) has a byte-identical
  `toas_and_parameters/` tree, so it is not used.
- J1741+1351 has a `.par` in `all/` but no `.tim` in either part.
- Realized: 114,823 TOAs in 31 samples, 918,584 bytes primary (plus 459,292
  bytes auxiliary int32). TOAs per pulsar: median 3,306 (J1730-2304), min 385
  (J1832-0836), max 11,637 (J0437-4715). Only one commented (excluded) TOA line
  occurs in the whole `all/` set; the only directives are `FORMAT 1` and
  `MODE 1`.

## Scripts

- `download.sh`: checks licence, access, PID and DOI in the collection JSON,
  then the toas README. It fetches each `.tim` from the stable
  `https://data.csiro.au/dap/ws/v2/collections/59423/data/<id>` endpoint
  (resumable curl) rather than from the expiring presigned S3 links. Last, it
  validates the files with `scripts/ppta_tim.py check-download`: pinned
  size/sha256/count, a FORMAT 1 header, 5+17-digit MJD tokens, and site `pks`.
- `build.sh`: parser self-test on a synthetic tim, then the build. Writes
  `samples/`, `index/.../samples.jsonl` and `filtered/.../ingest_stats.json`.
- `verify.sh`: `scripts/verify_ppta.py` re-parses with an independent regex.
  It checks that each stored double is the nearest binary64 to `0.<17 digits>`,
  that values lie in [0,1) with no NaN, that the integer MJDs match, per-sample
  distinctness, index fields and hashes, the floors, and the manifest totals.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/csiro_ppta_dr3_pulsar_toa_frac_day_f64/`.

## Attribution

Zic, A. et al. (2023): Parkes Pulsar Timing Array Third Data Release (part 1 of
2). v2. CSIRO. Data Collection. https://doi.org/10.25919/j4xr-wp05. Derived
samples are shared under CC BY-SA 4.0.
