# JWST EDB: TCS heater-control-loop instrument-panel thermistor temperatures (float64)

This recipe collects JWST Thermal Control Subsystem (TCS) heater-control-loop
(HTCL) thermistor temperatures from the public MAST JWST Engineering Database
(EDB) API. It keeps the seven **heater-cycled A-side** instrument-panel
mnemonics on 159 whole UTC days: the 1st, 11th and 21st of every month,
2022-08-01 .. 2026-12-21, which is the same day grid as the accepted EDB
siblings. That gives 1,113 mnemonic-days. Each sample is one mnemonic over
one UTC day: about 2,636 little-endian float64 values in kelvin at the native
32.768 s cadence.

- Series: `tcs_htcl_panel_thermistor_temperature_f64`, one primary series
  with 1,113 samples (2,545-2,640 values each, 2,934,113 values in total).
- Files: `samples/<id>/tcs_htcl_panel_thermistor_temperature_f64/<MNEMONIC>_<YYYYMMDD>.f64`
- Size: 23,472,904 bytes of output from a 193,811,478-byte download (1,113
  CSVs of 174,113-174,363 bytes each; first download 2026-12-25, 0
  replacements, the December 2022 safe-mode days included).
- License: MAST data-use policy. NASA mission data at MAST are public domain
  (CC0). EDB telemetry is not exclusive-access data, an HLSP, or DSS/GSC.

## Source and mnemonics

The endpoint is
`https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/<MNEMONIC>-<YYYYMMDD>T000000-<YYYYMMDD>T235959.csv`.
It returns `theTime,MJD,euvalue,sqldataType` rows. It also returns one
boundary row before the window and one after it, and it ignores HTTP Range.

The EDB dictionary (`Mast.JwstEdb.Mnemonics`, 14,690 mnemonics, probed
2026-12-25) lists 20 `ST_ZTC*` mnemonics: 10 A-side sensors and their 10
B-side redundant twins. All have subsystem TCS, `sqlDataType` `float` and
unit field `None`. The unit is inferred to be kelvin from the values
(279.9-283.6 K). All share the 32.768 s cadence and one thermistor
calibration (see Lattice).

Statistics on seven probe days (2022-08-01, 2022-12-11 during the December
2022 safe-mode event, 2023-03-01, 2024-11-01, 2025-06-15, 2026-12-01,
2026-12-21):

| mnemonic | dictionary description | levels/day | range (K) | mode share | adjacent repeats | kept |
|---|---|---|---|---|---|---|
| ST_ZTC1FGSIA | HTCL17 Thermistor #1 - FGS/IRSU Panel Temperature A | 31-33 | 280.425-281.175 | 6.8-7.8% | 5.0-6.4% | yes |
| ST_ZTC1MIRIA | HTCL14 Thermistor #1 - MIRI/DITCE Panel Temperature A | 37-38 | 280.239-281.128 | 4.1-5.0% | 0.9-1.4% | yes |
| ST_ZTC2FGSIA | HTCL23 Thermistor #2 - FGS/IRSU Panel Temperature A | 30 | 280.053-280.729 | 5.2-5.9% | 1.2-1.6% | yes |
| ST_ZTC2MIRIA | HTCL22 Thermistor #2 - MIRI/DITCE Panel Temperature A | 12-26 | 281.907-282.548 | 7.2-13.0% | 9.6-11.9% | yes |
| ST_ZTC2NRCDA | HTCL20 Thermistor #2 - NIRCam Panel Temperature A | 51-55 | 279.937-281.222 | 4.2-5.1% | 0.6-1.2% | yes |
| ST_ZTC3FGSIA | HTCL19 Thermistor #3 - FGS/IRSU Panel Temperature A | 17-18 | 280.449-280.870 | 10.0-11.9% | 20.4-22.6% | yes |
| ST_ZTC3NRCDA | HTCL18 Thermistor #3 - NIRCam Panel Temperature A | 44 | 280.309-281.316 | 3.6-4.2% | 1.1-1.9% | yes |
| ST_ZTC1NRCDA | HTCL16 Thermistor #1 - NIRCam Panel Temperature A | 3-6 | 282.31-282.45 | 31-76% | 52-63% | no (passive) |
| ST_ZTC1NRSPA | HTCL15 Thermistor #1 - NIR Spec Panel Temperature A | 3-4 | 283.44-283.56 | 55-66% | 52-53% | no (passive) |
| ST_ZTC2NRSPA | HTCL21 Thermistor #2 - NIR Spec Panel Temperature A | 3-5 | 281.79-281.93 | 44-76% | 50-63% | no (passive) |

### Group exclusions

These exclusions were decided before download and apply to whole groups. No
day-by-day cherry-picking is involved.

- **B-side twins (`ST_ZTC*B`)**: these are redundant sensors on the same
  panels (symmetric siblings), so they are left out.
- **Passive A-side panels** (`ST_ZTC1NRCDA`, `ST_ZTC1NRSPA`, `ST_ZTC2NRSPA`):
  on every probed day from 2022 to 2026 they sit on 3-6 levels with a mode
  share up to 76%. That is a slow-drift, near-constant regime rather than a
  heater sawtooth. All 16 probed passive-panel days fail the per-day rule
  below, which requires at least 8 distinct values.

### Regime of the kept streams

Each kept stream is a heater on/off sawtooth with a period of about 10
samples (5.5 min). The temperature rises over 2-3 samples and decays over
6-7. Amplitude is 0.3-1.3 K around a panel-specific setpoint of 280-282.5 K.
The level-index trace of ST_ZTC1MIRIA on 2025-06-15 begins
`24 32 32 21 13 9 4 1 9 21 29 35 24 16 10 6 3 4 17 26 33 ...`.

The panels differ in setpoint and amplitude (12-55 levels per day), not in
generation process, unit, cadence or lattice. They are pooled into one
series for that reason. The mnemonic is kept in each file name and index row.

### Realized statistics (all 1,113 mnemonic-days, from build_stats.json)

| mnemonic | days | levels/day | levels over all days | range (K) | mode share |
|---|---|---|---|---|---|
| ST_ZTC1FGSIA | 159 | 30-33 | 34 | 280.425-281.198 | 6.6-8.2% |
| ST_ZTC1MIRIA | 159 | 37-39 | 40 | 280.239-281.151 | 4.0-5.1% |
| ST_ZTC2FGSIA | 159 | 30-31 | 31 | 280.053-280.753 | 5.0-6.6% |
| ST_ZTC2MIRIA | 159 | 11-35 | 37 | 281.883-282.740 | 5.7-14.6% |
| ST_ZTC2NRCDA | 159 | 51-55 | 57 | 279.937-281.245 | 4.0-5.6% |
| ST_ZTC3FGSIA | 159 | 16-19 | 19 | 280.449-280.870 | 10.0-12.2% |
| ST_ZTC3NRCDA | 159 | 43-45 | 45 | 280.309-281.340 | 3.5-4.9% |

The union of all stored values is 98 distinct levels. No value is
float32-exact. The worst adjacent-level residual against the cubic step
model is 0.0010 steps, well inside the 0.1 tolerance. Every nominal day was
usable, so no replacement was made. Because the level set of a panel barely
changes over four years, the per-panel setpoints are stable. The samples
differ in sawtooth phase, amplitude and duty cycle, and no two are
byte-identical.

The Strict v2 gate on the full build (2026-12-25) returned verdict OK. The
nearest family is `citibike_2024_trip_geocoords_f64:start_latitude_f64`
(fdist 0.160, d_bf 0.67, so not a clone). The depth-3 best ratio is 15.15x,
the production gap is -6.25%, and the mode share is 0.108. No sibling,
fill or interleave warnings were raised.

## Lattice (value representation)

Each value is one entry of a single **nonlinear thermistor-calibration
dictionary**. The step grows smoothly from 0.023230 K at 279.95 K to
0.024239 K at 283.55 K, with second differences of about 5e-6 K. The same
level values recur across different panels: 280.4488039856 appears on FGSI
TC1 and TC3, and 281.1749368522 on FGSI TC1 and NRCD TC2. The union of all
probed levels (99) forms one consistent lattice. The EDB holds the values as
SQL double. The CSV export prints them with **10 decimals**, which is an
export artifact: the decimal tail is the rounding of the dictionary entry
and carries no extra information. None of the probed values is
float32-exact.

The recipe stores `float(text)`, the closest double to the exported decimal,
without re-quantisation. Index min/max are computed from the stored doubles.
The raw thermistor count behind each level is not exposed by the export and
is not reconstructed.

The download validation tests a local step model, a cubic fit of step
against temperature:
`step(T) = 0.0234673943 + 2.28626e-4 x + 7.7758e-6 x^2 + 8.6639e-6 x^3` with
`x = T - 281`. Every pair of adjacent distinct levels of a day (when 25 steps
apart or fewer) must be within 0.1 of a whole number of steps. The worst
residual on the probes is 0.0004 steps. A half step or a 3-4 mK offset is
rejected.

## Width

The float64 words are the source representation: SQL double printed to 13
significant digits on a non-dyadic, non-uniform lattice. A float32 copy would
be lossy. Lattice-valued float64 precedents in the corpus include
`mast_jwst_edb_eps_bus_voltage_avg_f64` (a uniform averaged-ADC lattice) and
`dandi_001211_mouse_body_accelerometer_voltage_lattice_f64`.

## Novelty and why a fourth EDB family

The three accepted EDB recipes come from different subsystems and regimes:

- ACS attitude quaternion: piecewise constant.
- ACS FSM command angle: jitter around the guide loop.
- EPS bus voltage: a uniform ADC lattice dithering over 6-10 codes with
  29-48% repeats.

This recipe is TCS thermal telemetry. It is a **nonlinear** calibration
lattice (non-constant step) traced by a periodic heater sawtooth, with
12-55 levels per day, a 3.6-13% mode share and mostly 1-6% repeats (20% on
FGSI TC3). `novelty.py` (scout, 2026-12-25) found no recipe, registry,
ledger or downstream match for `ST_ZTC*`, HTCL or spacecraft thermistor
temperature.

The builder's Strict v2 pre-gate (2026-12-25) ran `zlsim.py gate` on 49
probe mnemonic-days (7 mnemonics x 7 days). It tested one pooled series plus
the seven per-mnemonic series:

- **Pooled series: verdict STRONG.** The nearest family is
  `citibike_2024_trip_geocoords_f64:start_latitude_f64` at fdist 0.252
  (d_bf 0.65), so it is not a clone. Best depth-3 ratio is 14.8x, the
  production gap is -6.78%, and the mode share is 0.10.
- None of the three EDB families, and none of the low-cardinality f64
  temperature families (e.g. NOAA CO-OPS air temperature), is among the ten
  nearest neighbours.
- The per-mnemonic series are all non-redundant (nearest fdist 0.19-0.57),
  with **no intra-recipe sibling clones** and no fill warnings.
- Advisory interleave hits at lag 6-7 (ST_ZTC2FGSIA, ST_ZTC2NRCDA,
  ST_ZTC3NRCDA) reflect the heater cycle period, not interleaved channels.

The near-duplicate-days concern is real but limited. A panel keeps nearly
the same level set from day to day, because its setpoint is fixed. The
sawtooth phase, amplitude and duty cycle change continuously, so no two
mnemonic-days are byte-identical. build and verify reject duplicate samples.

## Rules

- **Kept rows**: exactly those whose `theTime` date equals the requested day.
  The pre-window and post-window boundary rows are dropped.
- **Fatal** after one re-fetch: the header is not exactly
  `theTime,MJD,euvalue,sqldataType`, a row type is not `float`, time goes
  backwards, MJD is inconsistent with `theTime`, or a value is not finite.
- **Unusable mnemonic-day**, replaced by the same mnemonic on the next
  calendar day up to 10 days later. Any one of these makes a day unusable:
  - fewer than 2,000 or more than 2,700 kept rows;
  - fewer than 99% of spacings within 32.0-33.5 s;
  - fewer than 8 distinct values;
  - one value covering 80% or more of the rows;
  - any value outside 270-295 K, or with more than 10 decimals;
  - adjacent levels off the calibration lattice.

  Replacements are recorded in `downloads/<id>/download_plan.tsv` and
  `rejected_days.tsv`.
- **Pins**: after the first download, the source day, kept rows, CSV bytes
  and SHA-256 of each mnemonic-day are frozen into `days.tsv`. Any later
  deviation is fatal.

## Scripts

- `download.sh` runs these steps in order:
  1. The selftest.
  2. A liveness check on a one-minute window.
  3. Best-effort evidence checks: the dictionary records of the seven
     mnemonics (TCS / float / pinned tlmIdentifier and description) and the
     policy page.
  4. Each mnemonic-day, fetched serially and whole into a `.part` file
     (curl `--retry` with a stall timeout, no `--max-time`, 1 s pause), then
     validated with `scripts/edb_day.py`, applying the replacement rule.
     Completed day files are reused on re-run.
- `build.sh` runs the selftest and `scripts/build.py`. It writes the samples,
  the index (mnemonic, days, stored min/max, distinct count, mode share,
  lattice residual, float32-exact count, repeat fraction, SHA-256s) and
  `filtered/<id>/build_stats.json`, which holds per-mnemonic level counts,
  mode shares and ranges.
- `verify.sh` runs `scripts/verify_check.py`, an independent re-derivation
  using csv, Decimal, string-sliced timestamps and its own Decimal lattice
  test. It checks sample bytes, cadence, the 10-decimal export lattice, the
  calibration lattice per day and over the union of all levels, degeneracy,
  duplicates, pins, the index and the manifest totals.
- `scripts/make_days.py` documents how `days.tsv` (159 days x 7 mnemonics)
  was generated.
- `scripts/selftest.py` exercises both parsers on synthetic lattice
  sawtooth exports and on real level strings.
