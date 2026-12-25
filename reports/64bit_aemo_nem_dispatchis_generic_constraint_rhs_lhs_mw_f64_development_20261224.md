# AEMO NEM DispatchIS generic-constraint RHS/LHS float64 development

## Outcome

Accepted `aemo_nem_dispatchis_generic_constraint_rhs_lhs_mw_f64`. It collects two columns of the `DISPATCH.CONSTRAINT` (version 5) table in AEMO's public 5-minute DispatchIS reports:

- the right-hand-side limit (`RHS`)
- the solved left-hand-side value (`LHS`)

Both cover every NEMDE generic constraint: thermal, stability, FCAS requirement, system-strength and outage constraints.

The four accepted AEMO recipes use different tables:

- `aemo_nem_dispatch_regional_rrp_f64`: DISPATCHPRICE regional RRP
- `aemo_nem_dispatchload_unit_totalcleared_mw_f32`: DISPATCHLOAD unit targets
- `aemo_nem_fpp_bess_4s_measured_mw_f32`: FPPDAILY BESS UNIT_MW
- `aemo_nem_next_day_offer_sparse_maxavail_mw_u16`: Next_Day_Offer MAXAVAIL

Optimisation-model constraint limits and solved constraint activity are a quantity that no local or downstream family has. This recipe is the first use of the DispatchIS report stream. One repair cycle was used, documentation only: the README and manifest had kept probe-day ranges, and they now carry the realized build values.

## Source and rights

- Source: `https://nemweb.com.au/Reports/ARCHIVE/DispatchIS_Reports/PUBLIC_DISPATCHIS_<YYYYMMDD>.zip`
- Pinned scope: 100 daily archives, every 3rd day from 2026-03-01 to 2026-12-23. Names and byte sizes are pinned in `scripts/days.tsv` from the 2026-12-24 listing.
- Download: 578,156,413 bytes. nemweb publishes no checksums, so each archive is size-pinned and fully semantically decoded before it is kept. Local `SHA256SUMS` are then re-checked by verify.
- Rolling archive: the directory keeps about 375 days, so the earliest pin ages out around 2027-03. A 404 or size mismatch is fatal, with no substitution. The permanent MMSDM monthly `PUBLIC_ARCHIVE#DISPATCHCONSTRAINT#FILE01` is the documented fallback.
- License: AEMO Copyright Permissions. AEMO Material ('documents, reports ... made publicly available by AEMO') may be used 'for any purpose, but only with accurate and appropriate attribution'. This is the same grant as the four accepted AEMO recipes.

## Shape and conversion

- Natural record: one NEM trading-day archive, which nests 288 five-minute `PUBLIC_DISPATCHIS_<YYYYMMDDHHMM>_<seq>.zip` reports, each holding one MMS CSV.
- Extraction:
  - read every `D,DISPATCH,CONSTRAINT` row with version 5 required, mapping columns from the I-row header
  - keep `INTERVENTION = 0` rows only
  - order intervals by stamp and keep rows in published constraint order
  - write `float(RHS)` and `float(LHS)` as `<d`, one file per day per series
- Fatal in download, build and verify:
  - an empty, non-decimal or non-finite value
  - a field-count mismatch
  - a wrong version
  - a SETTLEMENTDATE outside the report interval
  - a repeated (interval, CONSTRAINTID)
- Missing interval reports are counted, never padded.
- MARGINALVALUE (about 98% zero) and VIOLATIONDEGREE (100% zero in the probe) are not collected; neither are IDs or timestamps.
- Float64 is the faithful width: values carry 8-10 significant digits on a 1e-5 lattice, and only about 17-19% are float32-exact.

## Accepted output

- Series: `rhs_mw_f64`, `lhs_mw_f64` (both primary, native_numeric, little-endian IEEE-754 float64)
- Samples: 100 per series, 200 total
- Values: 28,778,687 per series, 57,557,374 total
- Bytes: 230,229,496 per series, 460,458,992 total
- Values per sample: minimum 243,510 (20260310, 267 of 288 intervals present in the archive), median 285,633.5, maximum 335,713 (20260512)
- RHS range: -30,050.00041 (20260702) to 55,285.02123 (20260623). Placeholder and offset limits (±10000, -20050, -30050, 50000) are kept unclipped.
- LHS range: -5,874.06675 (20260623) to 6,749.63494 (20261105)
- Constraints per interval: 887 to 1,427
- Intervention rows dropped: 0
- Aggregate SHA-256 over the 200 samples in index order: `3ad52ab289f576fc24c1cde7b4eb306f29fee1d645d00f6c36b7ecf2dd9132bd`

Strict v2 verdict: OK.

| Series | best_bf | Nearest family (fdist, d_bf, c_top3) | gap_pct |
|---|---|---|---|
| RHS | 2.160 | TuTraSt zeolite methane grid (0.113, 0.41, 0.41) | +14.9 |
| LHS | 2.993 | JEFF-4.0 MF33 covariance (0.357, 0.27, 0.55) | -9.4 |

- RHS against `aemo_nem_dispatch_regional_rrp_f64`: fdist 0.149, but d_bf 0.067 and c_top3 0.119 are both above their thresholds, so it is not a clone.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: re-run by the judge, exit 0. All 200 samples are byte-identical to verify's independent decoder (testzip, csv.reader, SETTLEMENTDATE ordering). SHA256SUMS, index fields, stored-dtype min/max/distinct, degeneracy limits and manifest totals were all re-checked.
- Independent decode: a judge-written split-based decoder reproduced both series of 20260623 byte-for-byte.
- Bytes: struct inspection of 20260301, 20260623, 20260909 and 20261223 found:
  - 100% of values on the 1e-5 lattice, with no NaN or inf
  - RHS: 1.0-1.3% zeros, 13.6-15.6% integers, 15.9-17.2% float32-exact
  - LHS: 5.7-8.7% zeros, 16-20% integers, 16.5-20.6% float32-exact
  - 118k-235k distinct values per sample
  - the extremes trace to named constraints: DSNAP_INFO_NSW_INER, F_T++NIL_BLSPS_R5, N>>13_30_77
- Documentation: every number in the README and manifest was re-measured from the index and `ingest_stats.json`, and all of them match.
- Rights: the judge fetched the AEMO copyright page and confirmed the AEMO Material definition and grant text. The scripts contain no credentials, and the data contains no personal data.
- Novelty:
  - `novelty.py --terms` and the `--type/--instrument/--archive` checks found no prior use.
  - `--url` crashes on a repository URL (tool bug), so the judge grepped the manifests instead; no DispatchIS or DISPATCH.CONSTRAINT resource is used.
- Note: AEMO's data model gives no unit for RHS/LHS. A few information constraints, such as the inertia constraint DSNAP_INFO_NSW_INER, are not strictly MW. They are still the same field on the same lattice, from the same engine, so this is not a regime mix.
