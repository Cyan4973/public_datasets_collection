# JWST EDB: EPS main bus voltage, average of three readings (float64)

Each sample is one UTC day of the JWST Engineering Database (EDB) telemetry
mnemonic `SE_ZBUSVLT`. The EDB dictionary describes it as "Bus Voltage
(average of 1; 2; 3)": subsystem EPS, tlmIdentifier 29021, sqlDataType
`float` (SQL double), unit `V`. The data come from the public MAST JWST EDB
API, and each day is stored as raw little-endian float64 at the native
telemetry cadence of 1.024 s (84,375 rows per full day).

- Source: `https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/SE_ZBUSVLT-<YYYYMMDD>T000000-<YYYYMMDD>T235959.csv`
- License: MAST data-use policy. NASA mission data at MAST are public domain
  (CC0). EDB telemetry is not exclusive-access data, an HLSP, DSS or GSC.
  Rights handling is the same as in the accepted
  `mast_jwst_edb_acs_pointing_quaternion_command_q1_f64` and
  `mast_jwst_edb_acs_fsm_adu_command_angle_x_f64` recipes.
- Realized scope: 159 days, the 1st, 11th and 21st of every month from
  2022-08-01 to 2026-12-21 (`days.tsv`, pins frozen), with no replacements.
  13,412,720 values and 107,301,760 bytes of primary output, from
  871,748,419 bytes of CSV.

## What the numbers are

This is the regulated main power-bus voltage of the spacecraft, about
31.20 V, as reported by the Electrical Power Subsystem. The onboard value is
the mean of three bus-voltage ADC readings. Every value is therefore an
integer multiple of one third of the single-reading step:

    v = k * 0.0024415552707065 V      (single-reading step ~7.3247 mV)

Realized output (159 days, 0 replaced, 13,412,720 values): k ran from
12775 to 12799, i.e. 31.1909-31.2495 V. Exact-Decimal residuals are within
the 10-decimal print rounding on every value (checked by verify.sh). Codes
12779-12782 carry 99.5% of all values. The extreme codes 12775 and
12785-12799 are isolated short excursions (1-12 samples each over the whole
corpus). They are kept as recorded and not filtered. The signal dithers
between adjacent levels:

| quantity (159 realized days) | range |
|---|---|
| values per day | 81,447-84,378 (median 84,375; 2026-08-11 has a telemetry gap) |
| distinct levels per day | 6-10 (16 across all days) |
| most common level (top-level fraction) | 43.0-53.9% of rows |
| adjacent repeats | 28.7-48.0% |
| float32-exact values | 0 of 13,412,720 |

The trend over the years is a slow widening of the level spread (more
k = 12777/12784 visits in 2025-2026), with fewer repeats.

### Width

The source declares SQL double, and the export prints 12 significant digits.
The lattice step is non-dyadic (one third of the ADC step), so no value is
float32-exact. The float64 words are the source representation, stored
without rounding or re-quantisation (`float()` of the decimal text, which is
correctly rounded). The integer code k would be a derived re-expression, so
this recipe does not emit it. Accepted precedents that store ADC-lattice
voltages as float64:
`bsebench_tum_vtc5a_checkup_cell_voltage_lattice_f64` and
`physionet_cogwear_muse_s_raw_eeg_microvolt_lattice_f64`. Note that this
stream has far fewer levels (6-10 per day) than those precedents.

### Novelty

There was no earlier recipe for SE_ZBUSVLT or for spacecraft bus voltage.
The two accepted JWST EDB recipes come from the ACS subsystem: a
piecewise-constant attitude quaternion and a jittering FSM guide-loop
command. This recipe comes from EPS and is a few-level averaged-ADC lattice
stream. Strict v2 on the full 159-day output gave verdict OK:
- nearest family `noaa_coops_air_pressure_f64`, fdist 0.354, d_bf 0.42, not
  a clone. The next is `nasa_pcoe_igbt_aging_collector_emitter_voltage_transient_f64`
  at fdist 0.445 (d_bf 0.02, but c_top3 0.32), not a clone;
- the lattice-f64 precedents above are not among the ten nearest families;
- best depth-3 ratio 43.9x (`zl.range_pack`);
- production gap -0.03%, i.e. at parity;
- no fill warning, since mode share is 0.534.

## Rules

- Kept rows: exactly those whose `theTime` date equals the requested day. The
  API returns one boundary row from before the window start (e.g.
  `2024-02-29 23:59:59.315`), and it is dropped, so adjacent days never
  overlap.
- Fatal (malformed, after one re-fetch): any of the following.
  - The header is not exactly `theTime,MJD,euvalue,sqldataType`.
  - A row has a type other than `float`.
  - Time goes backwards.
  - MJD is inconsistent with `theTime`.
  - A value is not finite.
- Unusable day, replaced by the next calendar day up to 10 days later: any of
  the following.
  - The day keeps fewer than 50,000 or more than 86,000 rows.
  - Fewer than 99% of spacings are within 1.000-1.048 s.
  - There are fewer than 3 distinct values.
  - One value covers more than 80% of the rows.
  - A value lies outside 30-33 V.
  - A value is more than 6e-11 V off the averaged-ADC lattice.

  Replacements are recorded in `downloads/<id>/download_plan.tsv` and
  `rejected_days.tsv`.
- Pins: after the first download, the source day, kept rows, CSV bytes and
  SHA-256 are frozen into `days.tsv`. From then on any deviation is fatal.

## Scripts

- `download.sh` runs the following steps.
  - It runs the selftest, then a liveness check on a one-minute window (the
    endpoint ignores Range).
  - It checks the dictionary record (EPS / float / V) and the policy
    evidence on a best-effort basis.
  - It fetches each day serially and whole into a `.part` file, using curl
    `--retry` with a stall timeout (`--speed-limit`/`--speed-time`), no
    `--max-time`, and a 2 s pause between days.
  - It validates each day with `scripts/edb_day.py` and applies the
    replacement rule.
- `build.sh` runs the selftest and `scripts/build.py`, which writes
  `samples/<id>/se_zbusvlt_bus_voltage_avg_f64/<YYYYMMDD>.f64` and
  `index/<id>/samples.jsonl`. The index includes min/max computed from the
  stored doubles, distinct count, mode fraction, lattice code range and
  float32-exact count.
- `verify.sh` runs `scripts/verify_check.py`, an independent re-derivation
  using csv, Decimal and string-sliced timestamps. It checks the sample
  bytes, cadence, the exact-Decimal lattice, degeneracy (distinct count and
  mode fraction), duplicates, the pins, the index and the manifest totals.
