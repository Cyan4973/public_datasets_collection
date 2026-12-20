# AEMO NEM DISPATCHLOAD unit dispatch target (TOTALCLEARED, MW) float32 development

## Outcome

Accepted `aemo_nem_dispatchload_unit_totalcleared_mw_f32`. It holds the NEM Dispatch Engine (NEMDE) 5-minute dispatch target for every dispatchable unit (DUID) in Australia's National Electricity Market. The source is the MMS Data Model table `DISPATCHLOAD`, report `DISPATCH.UNIT_SOLUTION`, column `TOTALCLEARED`. One sample is one DUID's series over one calendar month.

The family is distinct from the two accepted AEMO recipes from the same archive:
- `aemo_nem_dispatch_regional_rrp_f64` holds regional prices (DISPATCHPRICE).
- `aemo_nem_fpp_bess_4s_measured_mw_f32` holds 4-second SCADA measured MW for batteries only (FPPDAILY).

TOTALCLEARED is the market's operating instruction, an LP solution, not measured output. It is zero-heavy, ramp-limited for thermal units, forecast-capped with up to 5 decimals for semi-scheduled wind and solar, and signed for bidirectional storage.

## Source and rights

- Source: AEMO NEMweb MMSDM monthly archive, `MMSDM_YYYY_MM/MMSDM_Historical_Data_SQLLoader/DATA/PUBLIC_ARCHIVE#DISPATCHLOAD#FILE01#YYYYMM010000.zip`, 2025-12 to 2026-11.
- Download: 12 zips, 1,500,587,814 bytes, pinned by URL and listed size in `scripts/resources.tsv`. nemweb publishes no checksums. `download.sh` enforces sizes, zip CRCs and CSV semantics (report header, UNIT_SOLUTION header, at least 1,000,000 in-month rows, at least 300 DUIDs, END OF REPORT footer), then writes SHA256SUMS.
- Licence: AEMO Copyright Permissions. "AEMO confirms its general permission for anyone to use AEMO Material for any purpose, but only with accurate and appropriate attribution". AEMO Material covers material created by AEMO and made publicly available.
  - aemo.com.au answers 403 to scripts, so the judge verified the text on Wayback snapshot 20251228101817.
  - The CSV report header marks the file PUBLIC.
  - This is the same basis as the two accepted AEMO recipes.

## Shape and conversion

- Columns are keyed by name from the `I,DISPATCH,UNIT_SOLUTION,6` header; schema version 6 holds in all 12 months.
- Rows kept: `D` rows with `INTERVENTION=0` and `SETTLEMENTDATE` in (month start, next month start].
- Dedup: per (SETTLEMENTDATE, DUID), the greatest (LASTCHANGED, RUNNO) wins. This window had 0 intervention rows, 0 out-of-window rows and 0 duplicates.
- Values are ordered by SETTLEMENTDATE. `float(text)` is packed little-endian IEEE-754 binary32. Index min/max come from the stored float32 values.
- DUID-months whose stored values are all identical are dropped and counted: 1,874, every one all-zero. No other selection is applied, and there is no zero-fraction filter.
- Missing intervals are counted, never filled. 11 samples have them, 38,016 intervals in total. All are contiguous leading or trailing gaps from mid-month registration or retirement. There were 0 blank values.
- Width: the source is Oracle NUMBER(15,5) decimal text, and 70% of source values are integers.
  - 626,579 of 42,696,000 values (1.47%, in 1,838 samples) do not reproduce their 5-decimal text from float32. The maximum error is half a ulp, at most 6.1e-5 MW at 1,800 MW.
  - The per-sample count is recorded as `f32_nonroundtrip_5dp`.

## Accepted output

- Primary series: `aemo_nem_dispatch_unit_totalcleared_mw_f32`, float32 LE, `float_format = "ieee754"`.
- Samples: 4,878 DUID-months (383-424 per month) from 464 distinct DUIDs; 544-579 DUIDs were seen per month.
- Values: 42,696,000. Bytes: 170,784,000.
- Sample length: median 8,928 values (31-day month); minimum 864 (WAMBOWF2, 2026-04, newly registered); maximum 8,928.
- Range: -850 to 1,800 MW. 708 samples go negative, all of them bidirectional BESS DUIDs (70 DUIDs). Scheduled loads such as SNOWYP are positive, so the README's "and scheduled loads" is inaccurate.
- Zeros: 50.9% of values. Per-sample zero-fraction quartiles are 0.18 / 0.55 / 0.76. Samples at least 90% zero hold 16.3% of bytes; this is OCGT peaker and storage idle time.
- Strict v2 (driver): STRONG.
  - Nearest: `local:cmip6_gfdl_cm4_historical_siday_siconc_f32` (fdist 0.6156, d_bf 3.59, c_top3 1.32).
  - best_bf 241.4 (top op `zl.divide_by_gcd`); gap_pct -6.79.
  - No redundant series, no sibling clones, no interleave warnings.
  - Fill warning: mode_share 0.9953, justified below.

## Judge checks

- `python3 tools/autocollect/gate.py staging/aemo_nem_dispatchload_unit_totalcleared_mw_f32`: PASS with no warnings.
- `bash staging/.../verify.sh` (run by the judge): `verify=ok samples=4878 values=42696000 bytes=170784000 dropped_constant=1874 zero_fraction=0.5085`. It re-derives every month with an independent parser and byte-compares every sample.
- `build.sh` reads only local zips, whose pinned sizes it checks; it makes no network access. There are no credentials in any script.
- Bytes: 16 samples decoded with `struct`. Ranges are plausible:
  - BW01 254-660 MW, its unit rating
  - TARONG#2 140-350
  - ARWF1 0-217 with 5-decimal values
  - TUMUT3 0-1,800
  - HPR1 and WALGRV1 signed

  Exponent fields are consistent with binary32.
- Raw-text spot check (2025-12): ARWF1, BW01, HPR1 and WALGRV1 rows give stored == float32(TOTALCLEARED text). These are not the INITIALMW values.
- Width recount from raw text (2025-12): 55,287 non-round-trip values, exactly equal to the index sum; max error 5.73e-5 MW.
- Duplicates: 5 byte-identical pairs (DRXNDE01/DRXNDW01, JLA01/03, BBTHREE1/2, DRXNDA02/03, DRYCGT1/2) are twin units given identical dispatch. 26 samples have at least 95% equal active values with a sibling (KAREEYA, BARRON hydro). This is natural and negligible.
- Fill: the near-empty tail is real peakers (VPGS, CG, JLA/JLB, MSTUART, DRYCGT, ...). Only 59 samples (2.0 MB) have 10 or fewer nonzero values. The exactly-constant months were dropped.
- Licence text read on the Wayback snapshot; DUIDs are not personal data.
- Novelty: `novelty.py` was run through a /tmp wrapper, because the tool crashes on an invalid IPv6-like URL in another recipe. That is a tool bug, worth fixing.
  - The URL match covers only the two accepted AEMO recipes, which use other tables.
  - No local, registry, ledger or downstream hits for DISPATCHLOAD/TOTALCLEARED.
  - `--type generator_dispatch_target` 0, `--instrument` 0, `--archive aemo_nemweb_mmsdm` 1 (RRP f64).
