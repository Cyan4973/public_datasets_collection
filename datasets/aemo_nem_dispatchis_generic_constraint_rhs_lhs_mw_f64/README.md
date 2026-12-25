# AEMO NEM DispatchIS generic-constraint RHS / LHS (MW, float64)

AEMO's market engine (NEMDE) solves the National Electricity Market dispatch
every 5 minutes subject to ~890-1,430 *generic constraints* (thermal network
limits, stability limits, FCAS requirements, system-strength and outage
constraints). The public DispatchIS report publishes, for every invoked
constraint and interval, the table `DISPATCH.CONSTRAINT` (version 5) with:

- `RHS`: the right-hand-side MW limit enforced in that run. Static constraints
  carry exact integer or one-decimal limits (150, -19.8, 10000 placeholder);
  dynamic constraints carry a limit recomputed every interval from SCADA
  terms on a 1e-5 lattice (e.g. 10051.42234).
- `LHS`: the solved left-hand-side value: the sum of factor x dispatch
  target terms (many zeros and small integers, mixed with continuous solved
  values).

This recipe collects both as little-endian float64, one sample per trading
day per series.

## Scope

- Source: `https://nemweb.com.au/Reports/ARCHIVE/DispatchIS_Reports/PUBLIC_DISPATCHIS_<YYYYMMDD>.zip`
- 100 trading days: every 3rd day from 2026-03-01 to 2026-12-23. Names and
  byte sizes are pinned in `scripts/days.tsv` from the 2026-12-24 listing.
  Total download: 578,156,413 bytes.
- Each daily zip nests 288 five-minute reports
  `PUBLIC_DISPATCHIS_<YYYYMMDDHHMM>_<seq>.zip`, which cover intervals ending
  day 00:05 to day+1 00:00. Each report holds one AEMO MMS CSV.
- Probe days (2026-03-01, 2026-06-15, 2026-12-22) gave 256k-282k rows per
  day, so about 2.05-2.26 MB per series per day. See the realized output below.

**Rolling archive.** `Reports/ARCHIVE/DispatchIS_Reports` keeps about 375
days. The earliest pinned day (2026-03-01) should stay listed until about
2027-03. The following are fatal, and no other day is substituted:

- a 404 (the day has rolled out of the archive)
- a size mismatch against the pin

To rebuild after the pinned days have rolled off, re-pin newer days, or
switch to the permanent MMSDM monthly
`PUBLIC_ARCHIVE#DISPATCHCONSTRAINT#FILE01#<YYYYMM>010000.zip` (same columns,
~195 MB per month).

## Pipeline

- `download.sh` does the following:
  - a liveness check (one-byte range GET)
  - for each pinned day, `curl -C -` with retries and a stall-based speed
    limit, into a `.part` file
  - an exact size check against the pin
  - full semantic validation (`scripts/validate_day.py`)
  - the rename into place, then `SHA256SUMS`
- `build.sh` runs `scripts/build.py`, which uses `scripts/dispatchis.py`:
  - reads each nested zip from memory (`io.BytesIO`)
  - maps columns from the `I,DISPATCH,CONSTRAINT,5` header; version 5 is
    required in every report and every row
  - keeps `INTERVENTION = 0` rows
  - orders reports by interval stamp and keeps rows in published order
  - writes `float(RHS)` and `float(LHS)` as `<d`
  - writes the index `samples.jsonl` (with `trading_day`, `interval_reports`,
    and min/max/distinct taken from the stored float64)
  - writes per-day stats to `filtered/<id>/ingest_stats.json`: intervals
    present, rows, rows per interval, and intervention rows dropped
- `verify.sh` runs `scripts/verify.py`, an independent decoder:
  - `testzip` and `csv.reader`, with intervals ordered by the parsed
    `SETTLEMENTDATE` of the rows
  - byte-compares every sample and re-checks `SHA256SUMS` and the index
    fields
  - enforces the same fatal missing-value policy
  - rejects degenerate samples: fewer than 50,000 values, fewer than 10,000
    distinct values, or a single value over 25 % of the sample
  - fails if RHS and LHS are identical
  - checks the manifest totals

## Policies

- **Fatal, with no fill and no sentinels**, in download validation, build
  and verify:
  - an empty, non-numeric or non-finite RHS/LHS (E-notation such as
    `5E-05`, which AEMO uses for magnitudes below 1e-4, is accepted and
    parsed with `float()`)
  - a field-count mismatch
  - a version other than 5
  - a row whose `SETTLEMENTDATE` is outside its report's interval
  - `INTERVENTION` other than 0/1
  - a repeated (interval, CONSTRAINTID)
- **Missing interval reports** are counted per day and never padded.
- **No clipping.** Placeholder or offset limits (±10000, -20050, -30050,
  50000) and dynamic limits from -30,050.00041 to 55,285.02123 MW are genuine
  published values.
- **Not collected:**
  - MARGINALVALUE (shadow price): ≥ 98.8 % zero
  - VIOLATIONDEGREE: 100 % zero in the probe day
  - IDs, timestamps, and the other DISPATCHIS tables. Regional RRP from
    DISPATCHPRICE is already in `aemo_nem_dispatch_regional_rrp_f64` via
    MMSDM.

## Width

The values are decimal text with at most 5 decimals and 8-10 significant
digits. Measured over 20 of the built days, only 16.8 % of RHS values and
18.6 % of LHS values are float32-exact, so float64 is the faithful width.

## Realized output (build of 2026-12-24)

- 100 samples per series, 28,778,687 values per series, 230,229,496 bytes
  per series, 460,458,992 bytes in total. Each sample has 243,510
  (20260310, 267 intervals) to 335,713 (20260512) values; per-series median
  285,633.5.
- Realized value ranges (from the index min/max of the stored float64):
  - RHS: min -30,050.00041 (20260702), max 55,285.02123 (20260623)
  - LHS: min -5,874.06675 (20260623), max 6,749.63494 (20261105)
- Rows (constraints) per interval: 887-1,427 (from `ingest_stats.json`).
- 99 days have all 288 interval reports. 20260310 has 267 (21 missing in
  the archive). Its 243,510 values are kept as published and not padded;
  the count is recorded in `ingest_stats.json` and in the index
  `interval_reports`.
- No INTERVENTION = 1 rows were found in any pinned day.

## Breadth check (full build)

`zlsim.py gate` (Strict v2, thresholds fdist 0.15 / d_bf 0.05 / c_top3
0.10) gave verdict **OK**, with no redundant series and no sibling clones.

| Series | best_bf | Nearest (fdist, d_bf, c_top3) | gap_pct |
|---|---|---|---|
| RHS | 2.160 | materialscloud TuTraSt grid (0.113, 0.41, 0.41) | +14.9 |
| LHS | 2.993 | NEA JEFF-4.0 MF33 covariance (0.357, 0.27, 0.55) | -9.4 |

Borderline: RHS against `aemo_nem_dispatch_regional_rrp_f64` gives fdist
0.1488, which is under the 0.15 threshold. It is not flagged as a clone
because d_bf 0.0667 and c_top3 0.1187 are both above their thresholds. LHS
against that recipe is far apart (fdist 0.39). RHS and LHS are not sibling
clones of each other.

## License

AEMO Copyright Permissions: general permission to use AEMO Material for any
purpose with attribution
(<https://www.aemo.com.au/privacy-and-legal-notices/copyright-permissions>).
This is the same grant as the four accepted AEMO recipes. Attribute AEMO as
the author.
