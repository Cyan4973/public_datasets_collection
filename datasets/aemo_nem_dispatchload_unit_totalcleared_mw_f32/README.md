# AEMO NEM DISPATCHLOAD unit dispatch targets (TOTALCLEARED, MW), float32

Every 5 minutes the National Electricity Market Dispatch Engine (NEMDE) solves
the dispatch LP. It publishes, for each dispatchable unit (DUID), the MW target
the unit must reach by the end of the interval (`TOTALCLEARED` in MMS table
`DISPATCHLOAD`, report `DISPATCH.UNIT_SOLUTION`). This recipe collects that
target for every DUID over the 12 months 2025-12 .. 2026-11. One sample is one
DUID's series over one calendar month: about 8,640 float32 values for a
30-day month, ordered by interval-ending `SETTLEMENTDATE`.

## Source and licence

- AEMO NEMweb MMSDM monthly archive, `MMSDM_YYYY_MM/MMSDM_Historical_Data_SQLLoader/DATA/`.
- One `PUBLIC_ARCHIVE#DISPATCHLOAD#FILE01#YYYYMM010000.zip` per month, 112-131 MB
  each, 1,500,587,814 bytes in total, pinned in `scripts/resources.tsv`.
  `#` is URL-encoded as `%23`.
  `discover.sh` regenerates the table from the directory listings. It knows
  both naming eras, including the pre-2024-08 `PUBLIC_DVD_DISPATCHLOAD_*`
  names. It records every `FILEnn` part, and the builder merges parts per
  month. Every month in this window has a single part.
- Licence: AEMO Copyright Permissions, "general permission for anyone to use
  AEMO Material for any purpose, but only with accurate and appropriate
  attribution". This is the same basis as the accepted
  `aemo_nem_dispatch_regional_rrp_f64` and
  `aemo_nem_fpp_bess_4s_measured_mw_f32`.

## Conversion

1. Stream the single CSV member (about 1.15 GB uncompressed per month). Key
   columns on the latest `I,DISPATCH,UNIT_SOLUTION,<ver>` header row. The
   observed schema version is 6. Lookups are by column name, so the version
   number does not matter.
2. Keep `D,DISPATCH,UNIT_SOLUTION` rows with `INTERVENTION=0` whose
   `SETTLEMENTDATE` lies in (month start, next month start].
3. Dedupe per (`SETTLEMENTDATE`, `DUID`). The greatest (`LASTCHANGED`, `RUNNO`)
   wins; on exact ties the later file row wins.
4. Order by `SETTLEMENTDATE`. File order is not guaranteed chronological.
5. Convert with `float(TOTALCLEARED)`, pack as `<f`, and write one
   `YYYYMM_<DUID>.bin` per DUID-month.
6. Drop DUID-months whose stored values are all identical (almost all
   all-zero: offline or mothballed units). The drops are counted per month in
   `filtered/<id>/ingest_stats.json`. No zero-fraction or other cherry-picking
   is applied, so peakers with a few dispatch events stay in.

Missing intervals are reported per sample and never filled. They come from
mid-month registration or retirement, or from a blank `TOTALCLEARED`.
Malformed or non-finite text is fatal.

`verify.sh` re-derives every DUID-month with an independent parser: byte
`split(',')` with a field-count guard, integer minute arithmetic, and
append-then-sort dedup. It byte-compares every sample and checks that the
emitted set equals the re-derived non-constant set. It also checks index
fields, dropped counts, finiteness, a [-3000, 3000] MW domain, strictly
increasing time, and the manifest totals.

## Homogeneity

The recipe emits one quantity: NEMDE dispatch target in MW, from one table,
on a 5-minute lattice, with up to 5 decimals. The population is every DUID in
the dispatch solution:

- coal, gas, hydro: ramp-limited trajectories, mostly integer targets
- semi-scheduled wind and solar: forecast-capped, multi-decimal targets
- integrated/bidirectional batteries: signed targets, negative while charging
  (66 of 359 non-constant DUIDs in the probe went negative)
- scheduled loads

All of these are the same quantity produced by the same LP. If a judge prefers
a tighter regime, the fallback is to restrict to generating DUIDs, but nothing
in the probe or the early gate asked for that. INITIALMW (measured SCADA MW)
and FCAS enablement columns are deliberately excluded.

## Width honesty (float32 vs the NUMBER(15,5) source)

`TOTALCLEARED` is NUMBER(15,5). A 5-decimal value survives a float32
round-trip (print back with `%.5f`) only while |v| is small, roughly below
64-128 MW depending on the trailing digits. In a one-week probe of 2026-11
(780,083 kept values from 359 non-constant DUID-weeks), **1.38 %** of kept
values did not reproduce their source text from float32. Across all rows of
the probe the share was 0.6 %. The error is at most half a float32 ulp:
≤ 3.1e-5 MW at the probe's 855 MW maximum, and ≤ 6.1e-5 MW (2^-14) at the
realized 1,800 MW maximum, against a market resolution of 1e-5 MW. In the full
build the realized share is 1.47 % of all stored values.
The other ~98.6 % are exact: 65 % of all rows are 0, 78 % have no decimals,
and many others have 1-4 decimals.

The exact alternative would be float64, but 98.6 % of the values fit float32
exactly. float64 would mostly add zero mantissa bytes, which is a gratuitous
widening for a 32-bit slot. A scaled int64 at 1e-5 MW would be a local remap.
The recipe therefore keeps float32 and records the realized non-round-trip
count per sample (`f32_nonroundtrip_5dp` in the index) and in total
(`ingest_stats.json`). This follows the precedent of the accepted FPP float32
MW recipe.

## Realized scope (build of 2026-12-19)

- 12 months, 2025-12 .. 2026-11, one FILE01 part each, schema version 6
  throughout. Each month has 4.4-5.1 M `D,DISPATCH,UNIT_SOLUTION` rows; there
  were 0 intervention rows, 0 out-of-window rows and 0 duplicates in this window.
- 544-579 DUIDs per month. **4,878 samples** (383-424 per month) from 464
  distinct DUIDs: 42,696,000 float32 values, **170,784,000 bytes**.
- Median 8,928 values (a full 31-day month). The shortest sample is 864 values
  (WAMBOWF2, 2026-04, a newly registered unit). 11 samples have absent intervals,
  38,016 in total; 0 blank TOTALCLEARED values.
- 1,874 DUID-months were dropped as exactly constant, and every one was
  all-zero. No other selection was applied.
- 708 samples go negative (bidirectional storage charging and scheduled loads).
  The global range is -850 .. 1,800 MW.
- Zero share across the family: 50.9 %. The per-sample zero fraction has
  quartiles of 0.18 / 0.55 / 0.76. 16.4 % of samples are at least 90 % zero
  and 7.5 % are at least 99 % zero (peakers and storage that dispatch rarely).
  These are kept on purpose, as the policy above requires.
- Width honesty, realized: 626,579 of 42,696,000 values (**1.47 %**, spread
  over 1,838 samples) do not reproduce their 5-decimal source text from float32.

## Strict v2 / zlsim gate (full build)

- Verdict: `STRONG`. No series is redundant and there are no sibling clones
  (single primary series).
- Nearest family: `local:cmip6_gfdl_cm4_historical_siday_siconc_f32` and
  `tr_train:siconc_day_f32` (fdist 0.615, d_bf 3.59, c_top3 1.32), then
  `tr_train:air_rain` (fdist 0.647). The AEMO FPP BESS 4 s family is not among
  the 10 nearest neighbours.
- best_bf 241.4 (top op `zl.divide_by_gcd`), production gap -6.79 %. The
  oracle ratio is much higher than the probe's 29.3 because the gate's 12
  evenly spaced files include near-all-zero DUID-months.
- Fill warning: `mode_share` 0.9953. This is the maximum over 6 spaced files,
  so it is triggered by a near-all-zero peaker or storage month. It is expected
  and comes from real dispatch behaviour, not from fill.

## Early Strict v2 check (author phase, one-week probe; superseded by the full-build gate above)

The gate was run on a 30 MB range probe of the 2026-11 zip: 359 samples of
about 2,160 values each.

- Verdict: `OK`.
- Nearest family: `tr_train:siconc_day_f32` (fdist 0.217, d_bf 1.47).
- `aemo_nem_fpp_bess_4s_measured_mw_f32` was not among the near neighbours
  (all fdist > 0.66 beyond the first two).
- `epa_campd_hourly_unit_gross_load_mw_u16` is 16-bit, a different width.
- Production gap: −2.36 %.
- Best depth-3 operation: `zl.divide_by_gcd`, ratio 29.3.

## Files

- `discover.sh`, `scripts/parse_listing.py`: metadata-only resolution of
  monthly parts and sizes.
- `download.sh`, `scripts/validate_zip.py`: pinned, resumable curl download
  with semantic validation.
- `build.sh`, `scripts/build_totalcleared.py`: sample and index generation.
- `verify.sh`, `scripts/verify_totalcleared.py`: independent re-derivation.
