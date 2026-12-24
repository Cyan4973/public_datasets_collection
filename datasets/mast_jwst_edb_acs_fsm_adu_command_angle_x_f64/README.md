# JWST EDB: ACS ADU-commanded Fine Steering Mirror angle, X axis (float64)

Each sample is one UTC day of the JWST Engineering Database (EDB) telemetry
mnemonic `SA_ZADUCMDX`. The EDB dictionary describes it as "ADU Commanded FSM
Angle (on the sky) - X axis": subsystem ACS, sqlDataType `float` (SQL double),
unit `asec`. The data come from the public MAST JWST EDB API, and each day is
stored as raw little-endian float64 at the native telemetry cadence of 256 ms
(337,497-337,500 rows per full day).

- Source: `https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/SA_ZADUCMDX-<YYYYMMDD>T000000-<YYYYMMDD>T235959.csv`
- License: MAST data-use policy. NASA mission data at MAST are public domain
  (CC0). EDB telemetry is not exclusive-access data, an HLSP, DSS or GSC.
- Scope (realized 2026-12-24): 53 days, the 1st of every month from
  2022-08-01 to 2026-12-01, pinned in `days.tsv`. 17,887,373 values
  (337,497-337,499 per day), 143,098,984 bytes of primary output, from
  1,153,398,158 bytes of CSV. Two nominal days were replaced:
  2023-11-01 -> 2023-11-02 (64 ms high-rate segment, 398,107 rows) and
  2026-11-01 -> 2026-11-03 (2026-11-01 and 2026-11-02 each held one
  constant value all day).

## What the numbers are

This is the Fine Steering Mirror (FSM) X angle that the Attitude Control
Subsystem fine-guidance control law commands to the FSM Actuator Drive Unit,
expressed on the sky in arcseconds. During fine guiding the loop closes on
FGS guide-star centroids, and the FSM command cancels residual jitter and
drift. Dithers and small line-of-sight offsets also appear in it. It is a
control-loop output, so it varies continuously, with some held stretches:
probe days show 35-51% adjacent repeats, a modal value on 4-25% of rows,
values within about ±5 arcsec, and zlib-9 ratios of 1.6-2.1 on the packed
doubles.

This series is unlike the accepted sibling
`mast_jwst_edb_acs_pointing_quaternion_command_q1_f64`, which holds a
piecewise-constant attitude target at 1.024 s. On the realized 53-day build,
Strict v2 gave verdict STRONG, not redundant. The nearest family is
`zenodo_morphodunes_piv_f64` (fdist 0.450, d_bf 0.44, not a clone), q1 is at
fdist 0.90, the best depth-3 ratio is 2.64 (zl.delta_int), and the
production-model gap is -31.9%.

The Y-axis twin `SA_ZADUCMDY` is not emitted, as it is a symmetric sibling.
The measured FSM position (`SO_ZFXPOSNS`) is not emitted either, because it
uses a different unit, cadence and DAC lattice. Neither are the time and MJD
columns (proxies).

The MAST CSV prints the double with 10 fixed decimals, so the stored values
lie on a 1e-10 arcsec decimal lattice. That lattice is an export artifact.
No probed value is float32-exact.

## Rules

- Kept rows: exactly those whose `theTime` date equals the requested day. The
  API returns one boundary row from before the window start, and it is
  dropped, so adjacent days never overlap.
- Fatal (malformed, after one re-fetch): any of the following.
  - The header is not exactly `theTime,MJD,euvalue,sqldataType`.
  - A row has a type other than `float`.
  - Time goes backwards.
  - MJD is inconsistent with `theTime`.
  - A value is not finite.
- Unusable day, replaced by the next calendar day up to 10 days later: any of
  the following.
  - The day keeps fewer than 320,000 or more than 345,000 rows.
  - Fewer than 99% of spacings are at 256 ms. This marks another sampling
    regime, e.g. 2023-11-01 carries an 86-minute 64 ms high-rate segment and
    398,107 rows.
  - There are fewer than 1,000 distinct values.
  - One value covers more than 80% of the rows (safe mode, no fine guidance).
  - A value has |v| > 3600 asec.

  Replacements are recorded in `downloads/<id>/download_plan.tsv` and
  `rejected_days.tsv`.
- Window: commissioning months are excluded. 2022-01 ran at 1.024 s (all
  0.0) and 2022-03 at 64 ms (constant). The 256 ms cadence is present from
  2022-05, and the schedule starts at 2022-08-01, after science operations
  began.
- Pins: after the first download, the source day, kept rows, CSV bytes and
  SHA-256 are frozen into `days.tsv`. From then on any deviation is fatal.

## Scripts

- `download.sh` runs the following steps.
  - It runs the selftest, then a liveness check on a one-minute window (the
    endpoint ignores Range).
  - It checks the dictionary record and the policy evidence on a best-effort
    basis.
  - It fetches each day serially and whole into a `.part` file, using curl
    `--retry` with a stall timeout (`--speed-limit`/`--speed-time`), no
    `--max-time`, and a 2 s pause between days.
  - It validates each day with `scripts/edb_day.py` and applies the
    replacement rule.
- `build.sh` runs the selftest and `scripts/build.py`, which writes
  `samples/<id>/sa_zaducmdx_fsm_cmd_x_f64/<YYYYMMDD>.f64` and
  `index/<id>/samples.jsonl`. Index min/max are computed from the stored
  doubles.
- `verify.sh` runs `scripts/verify_check.py`, an independent re-derivation
  using csv, Decimal and string-sliced timestamps. It checks the sample
  bytes, cadence, the 10-decimal lattice, degeneracy (distinct count and mode
  fraction), duplicates, the pins, the index and the manifest totals.
