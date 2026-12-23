# AEMO NEM next-day energy offers: generation MAXAVAIL (uint16)

The maximum MW that each dispatchable unit (DUID) of Australia's National
Electricity Market offers to make available, as published by AEMO the day after
each trading day in the `Next_Day_Offer_Energy_SPARSE` report, table
`BIDS.BIDOFFERPERIOD_SPARSE` (version 2), column `MAXAVAIL`.

The SPARSE format replaced the dense per-interval `BIDPEROFFER` layout in the
NEMweb Reports area with the 2025-11 archive month. Each row is one
(DUID, offer version `OFFERDATETIME`, `DIRECTION`, period range
`PERIODID..PERIODIDTO`) tuple of the 288 five-minute intervals of the trading
day, and the report lists every rebid version of every unit. A value therefore
belongs to one sparse row, not to one interval. Long runs of repeats across
consecutive rebid versions are native to the product.

## Scope

- **Span:** 96 trading days, days 01/04/08/11/15/18/22/25 of each month
  2025-11 .. 2026-10 (all 12 monthly ARCHIVE bundles listed on 2026-12-23).
  - 8 reports per archive month, spread through the month, give about
    120 MB of primary output (the ~100 MB+ downstream target) from roughly
    a quarter of the ~355 published reports, while keeping the pure-Python
    scan bounded (about 2 s per report for build and 3 s for verify).
  - CURRENT dailies (2026-10-24 .. 2026-12-22) are not used, because they roll
    into ARCHIVE bundles after ~2 months and would break the pins.
- **Sample:** one sample per published trading-day report, `<YYYYMMDD>.bin`.
  It holds the `MAXAVAIL` of every `D,BIDS,BIDOFFERPERIOD_SPARSE` row with
  `DIRECTION = GEN`, in native file order: no sorting, no deduplication, and
  no expansion of period ranges to per-interval values (that would be a local
  remap).
- **GEN only:** each SPARSE report also carries `DIRECTION = LOAD` rows. LOAD
  is a separate regime (consumption availability of the charging side of
  bidirectional batteries plus a few scheduled loads, rebid very often). GEN
  and LOAD rows alternate in the file for bidirectional units, so mixing them
  would interleave two regimes. LOAD rows are counted per report
  (`load_rows`, `load_duids` in the index) and dropped.
- **Realized output** (rebuilt 2026-12-23; every figure below is printed by
  `python3 -I scripts/realized_stats.py --data-root .data` from
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`):
  - 96 samples, 60,075,727 values, 120,151,454 bytes; trading days
    2025-11-01 .. 2026-10-25.
  - values per sample 321,790-912,896 (median 625,990.5);
  - per-sample min 0 in every sample, per-sample max 1,200-1,800 MW (median
    1,800);
  - distinct values per sample 373-1,011 (median 541.5);
  - SPARSE rows per report 842,190-1,712,771; LOAD share of SPARSE rows
    38.5-61.8 % (mean 50.5 %), 60,491,443 LOAD rows dropped in total;
  - distinct DUIDs per report: GEN 420-451 (median 439), LOAD 51-72
    (median 63);
  - daily CSV size 136.9-270.4 MB.
- **Author probes** (2026-12-23, two reports, before the build; not realized
  figures):
  - 2025-11-01: 1,007,555 SPARSE rows, 541,112 GEN, GEN MAXAVAIL 0..1800,
    506 distinct values, top value 100 MW at 6.3 %.
  - 2026-10-01: 1,405,063 SPARSE rows, 735,798 GEN, 0..1800, 770 distinct,
    top value 8.1 %; only 38 % of LOAD rows that share a (DUID, version,
    period range) key with a GEN row have the same `MAXAVAIL`.
  - zlib compresses the GEN stream ~13x, and xz ~18x.
- **Not collected:** BIDDAYOFFER (price bands, rebid text), MNSP tables,
  BANDAVAIL1-10, PASAAVAILABILITY, FIXEDLOAD, ramp rates, DUIDs and
  timestamps.

## Download

`discover.sh` (run by the author on 2026-12-23) does two things:
- reads the ARCHIVE listing for each monthly zip's size;
- fetches each zip's last 64 KiB (the central directory) and pins every
  needed member in `scripts/members.tsv`: outer zip name + size, member
  name, offset, range length, CRC32 and size of the daily zip.

It was re-run the same day after widening from 4 to 8 days per month; the 48
original rows came out byte-identical and no outer zip size changed.

`download.sh` steps:
1. Liveness check, then a 1-byte range GET per outer zip. The total size from
   `Content-Range` must still equal the pin; a republished archive is fatal.
2. Range-fetch the 96 members (630,447,950 bytes) into
   `downloads/<id>/members/*.zipentry`. HTTP 206 is required, partial files
   resume manually, and transfers use `--speed-limit/--speed-time` with no
   `--max-time`.
3. Validate each member in full (`scripts/validate_member.py` →
   `offer_stream.scan_member`):
   - both deflate layers are stream-inflated and both CRC32s and sizes checked;
   - the C header must name `NEXT_DAY_OFFER_ENERGY_SPARSE`;
   - the `I,BIDS,BIDOFFERPERIOD_SPARSE,2` header must carry the needed
     columns;
   - every SPARSE row must have the header's field count, `BIDTYPE = ENERGY`,
     `TRADINGDATE` equal to the pinned day,
     `1 <= PERIODID <= PERIODIDTO <= 288`, `DIRECTION` in {GEN, LOAD} and a
     plain-integer `MAXAVAIL` in 0..65535;
   - the `C,"END OF REPORT",<n>` line count must match;
   - there must be at least 200,000 GEN rows.

   Invalid members are kept as `*.invalid` and all failures are reported at
   the end. `SHA256SUMS` is written at the end.

## Build and verify

- `build.sh` (local files only) re-runs the same streaming validator. It
  writes the GEN `MAXAVAIL` integers as `<H` to
  `samples/<id>/gen_maxavail_mw_u16/<YYYYMMDD>.bin`, then writes
  `index/<id>/samples.jsonl` (standard fields plus trading_date,
  source_member, min, max, distinct_values, sparse_rows, gen_rows, load_rows,
  gen_duids, load_duids, csv_size)
  and `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-derives every sample through an independent path: one-shot
  zlib inflate of the member, `zipfile` (CSV CRC), and `csv.reader` with
  header-name lookup. It byte-compares the result with the sample and also
  checks:
  - index fields and min/max/distinct;
  - >= 1,000 values, >= 50 distinct values and no value >= 80 % per sample;
  - manifest `sample_count`/`total_size_bytes` and the 1 GB cap.

Self-tests done at authoring:
- build and verify agree byte for byte on the two real probe members
  (2025-11-01, 2026-10-01);
- the validator rejects synthetic nested zips with decimal, empty, negative and
  > 65535 MAXAVAIL, non-ENERGY BIDTYPE, a wrong TRADINGDATE, an inverted
  period range, an unknown DIRECTION, and a wrong END OF REPORT count.

## License

AEMO Copyright Permissions (`LicenseRef-AEMO-Copyright-Permissions`), the same
evidence as the accepted `aemo_nem_dispatch_regional_rrp_f64`,
`aemo_nem_fpp_bess_4s_measured_mw_f32` and
`aemo_nem_dispatchload_unit_totalcleared_mw_f32` recipes. aemo.com.au answers
403 to scripts, so the page was read via Wayback snapshot 20251228101817:
"In addition to the uses permitted under copyright laws, AEMO confirms its
general permission for anyone to use AEMO Material for any purpose, but only
with accurate and appropriate attribution of the relevant AEMO Material and
AEMO as its author." Attribution: Australian Energy Market Operator (AEMO),
NEMweb Next_Day_Offer_Energy_SPARSE reports.

## Novelty and caveats

- **Novelty:** no local recipe, registry entry or downstream family references
  Next_Day_Offer, BIDOFFERPERIOD or MAXAVAIL (`novelty.py --terms`).
  - The accepted AEMO families collect other quantities: DISPATCHPRICE RRP
    (f64), DISPATCHLOAD TOTALCLEARED (f32) and FPP 4 s battery MW (f32).
  - The screened-out `aemo_nem_bidperoffer_d_energy_maxavail_u16` concerned the
    pre-5MS MMSDM BIDPEROFFER_D product (48 half-hourly values per DUID-day,
    concatenated). This recipe uses one published daily report per sample
    instead, with 321,790-912,896 GEN rows each.
- **Low entropy:** consecutive rebid versions repeat most period ranges, so
  the stream is very compressible. It is the native published offer stack,
  not a local duplication.
- **Width:** the u16 range is only partly used (per-sample max 1,200-1,800 MW in the realized build),
  but values exceed 255, so u16 is the natural width.
