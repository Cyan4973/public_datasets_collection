# AEMO NEM next-day offer SPARSE MAXAVAIL uint16 development

## Outcome

Accepted `aemo_nem_next_day_offer_sparse_maxavail_mw_u16` from AEMO's published
`Next_Day_Offer_Energy_SPARSE` daily reports (NEMweb Reports ARCHIVE). It took one repair cycle:
the scope was widened from 4 to 8 trading days per month, and all realized figures were
regenerated from the build index.

This family is distinct from the accepted AEMO recipes, which hold other quantities:
- `aemo_nem_dispatch_regional_rrp_f64`: 5-minute regional prices;
- `aemo_nem_dispatchload_unit_totalcleared_mw_f32`: NEMDE dispatch targets;
- `aemo_nem_fpp_bess_4s_measured_mw_f32`: 4-second SCADA battery power.

This recipe holds participants' offered maximum availability. Each value is one row of the
published sparse offer stack, and every rebid version is kept. It also differs from the
screened-out `aemo_nem_bidperoffer_d_energy_maxavail_u16`, which used the pre-5MS dense
MMSDM half-hourly product with concatenated 48-value records. Here each sample is one
published trading-day report.

## Source and rights

- Source: `https://nemweb.com.au/Reports/ARCHIVE/Next_Day_Offer_Energy_SPARSE/`.
  - Monthly outer zips `PUBLIC_NEXT_DAY_OFFER_ENERGY_SPARSE_{20251101..20261001}.zip`,
    148.6-256.0 MB each.
  - Each outer zip holds one nested daily zip per trading day.
- Pinning (`scripts/members.tsv`, written by `discover.sh` on 2026-12-23):
  - each outer zip's total size, re-checked through `Content-Range` before any download;
  - each member's offset, range length, CRC32 and uncompressed size.
- Downloaded: 96 members range-fetched (HTTP 206 required), 630,447,950 bytes. Both zip
  layers are CRC-checked and every SPARSE row is validated before a member is kept.
  `SHA256SUMS` is written at the end.
- License: AEMO Copyright Permissions (`LicenseRef-AEMO-Copyright-Permissions`).
  - The page defines AEMO Material as "documents, reports ... created by or on behalf of
    AEMO and made publicly available".
  - It grants "general permission for anyone to use AEMO Material for any purpose, but
    only with accurate and appropriate attribution".
  - It excludes only confidential and third-party-commissioned documents.
  - This is the same evidence as the three accepted AEMO recipes. It was read via Wayback
    snapshot 20251228101817, because aemo.com.au returns 403 to scripts.
- Safety: DUIDs are generating units. No participant IDs or rebid explanation text are
  collected, and there is no personal data.

## Shape and conversion

- Natural record: one published trading-day report, emitted as
  `samples/<id>/gen_maxavail_mw_u16/<YYYYMMDD>.bin`.
- Field: `D,BIDS,BIDOFFERPERIOD_SPARSE` (version 2) column `MAXAVAIL`. Columns are found by
  name from the I-row header.
- Rows kept: `DIRECTION = GEN` only. Rows stay in published file order; they are not sorted
  or deduplicated, and PERIODID..PERIODIDTO ranges are not expanded.
- LOAD rows are excluded as a separate regime: the battery charging side plus a few
  scheduled loads. They are 38.5-61.8% of SPARSE rows per report; 60,491,443 were dropped
  in total.
- Conversion: `int(MAXAVAIL)` packed as `<H`. The value is native integer MW, with no remap.
- Fatal conditions (no fill, no sentinels):
  - an empty, non-integer or > 65535 value;
  - a BIDTYPE other than ENERGY, or a TRADINGDATE other than the pinned day;
  - an invalid period range or an unknown DIRECTION;
  - an END OF REPORT line count that does not match.
- Low entropy (zlib about 10-19x per sample) is native. Consecutive rebid versions restate
  most period ranges, and a new sparse row starts whenever any offer field changes.

## Accepted output

- Samples: 96 (8 per month × 12 months, trading days 2025-11-01 .. 2026-10-25)
- Primary values: 60,075,727
- Primary bytes: 120,151,454
- Values per sample: 321,790 – 912,896 (median 625,990.5)
- Per-sample min 0; per-sample max 1,200 – 1,800 MW (median 1,800)
- Distinct values per sample: 373 – 1,011 (median 541.5)
- Most common value share per sample: 3.7% – 14.4%
- SPARSE rows per report: 842,190 – 1,712,771; GEN DUIDs per report 420 – 451
- Daily CSV size: 136.9 – 270.4 MB
- Aggregate decoded SHA-256 (samples concatenated in trading-date order):
  `b9aa3317bd8cb122e225a5c0ec488acb0429c03d49f75721236fd6c492cf70fb`
- Strict v2: STRONG.
  - best_bf 15.96, top op `zl.delta_int`, production gap −18.98%.
  - Nearest: `arcticdata_bgep_uls_ice_draft_cm_u16` at fdist 0.380 (d_bf 0.71,
    c_top3 1.12).
  - No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py staging/aemo_nem_next_day_offer_sparse_maxavail_mw_u16` passed with no
  warnings.
- **verify.sh:** I ran it myself and it exited 0. All 96 samples byte-match the independent
  zlib/zipfile/csv.reader re-derivation, and the index and manifest totals match.
- **My own decode:** an inline decoder of the 2026-07-01 member reproduced all 665,494
  sample values exactly. I also read the I-row header and checked the D-row layout
  (DUID, BIDTYPE, TRADINGDATE, OFFERDATETIME, PERIODID, PERIODIDTO, MAXAVAIL, ..., DIRECTION).
- **Downloads:** `sha256sum -c SHA256SUMS` passes for all 96 members. The driver's download
  logs show all 96 validated (48 + 48 across two runs, with no invalid members).
- **Bytes:** I inspected 6 samples across the year.
  - Values show realistic MW availability shapes: renewable ramps, plateaus and steps.
  - 3-12% of values are above 255, so u16 is the honest width.
  - Cross-day 32-gram overlap is 22-36%, so samples are not near-duplicates.
- **Realized figures:** I recomputed every README/manifest figure from `samples.jsonl` and
  `ingest_stats.json`, and all of them match. The repair-cycle-1 instructions are fully
  realized.
- **License:** I fetched the Wayback page with curl and read the quoted text in context.
- **Novelty:** term and breadth-key queries match nothing besides this recipe.
  `novelty.py --url` crashes on an unrelated malformed corpus URL, so I checked URLs
  through the registry and ledger by grep instead.
- **Scripts:** build.sh, verify.sh and scripts/*.py make no network calls, and no script
  contains credentials.
