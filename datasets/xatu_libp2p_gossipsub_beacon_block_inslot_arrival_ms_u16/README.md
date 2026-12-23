# xatu_libp2p_gossipsub_beacon_block_inslot_arrival_ms_u16

Ethereum mainnet consensus-layer P2P telemetry from the ethPandaOps Xatu
`libp2p_gossipsub_beacon_block` public parquet exports (CC BY 4.0). Each
sample is one UTC day of slot start. It holds the delay, in milliseconds
after the slot's wall-clock start, at which each of the four Xatu cl-mimicry
sentries received the slot's new beacon block over libp2p gossipsub. Only
blocks received during their own slot are kept (`slot == wallclock_slot`).
Values are written in parquet row order as little-endian `uint16`.

## Source and license

- Schema: <https://github.com/ethpandaops/xatu-data/blob/master/schema/libp2p_.md>
  (section `libp2p_gossipsub_beacon_block`: `propagation_slot_start_diff
  UInt32`, "Difference in slot start time for propagation"; `slot`,
  `wallclock_slot` "Slot number of the wall clock when the event was
  received"). The export is partitioned daily on `slot_start_date_time`.
- Files: `https://data.ethpandaops.io/xatu/mainnet/databases/default/libp2p_gossipsub_beacon_block/YYYY/M/D.parquet`
- License: the xatu-data README says "This work is licensed under CC BY 4.0",
  and its License section says "Code: MIT / Data: CC BY". Attribution:
  ethPandaOps, Xatu data. This is the same bucket and license as the 9
  accepted `xatu_*` recipes.

## Window

All 347 days from 2024-04-26 to 2025-04-07 are pinned in `dates.tsv` with
content-length, ETag, Last-Modified and footer row count. These come from a
HEAD and footer probe on 2026-12-23 (`discover.sh` documents the HEAD part).
There is no thinning.

- **Start.** 2024-04-18 .. 2024-04-25 are identical 0-row placeholder
  objects (6,269 B, one shared ETag, written 2025-04-29). 2024-04-26 is the
  first real export: it is a partial day with 22,607 rows, whose first slot
  starts at 05:07 UTC.
- **Empty day.** 2024-06-30 has 0 rows, as in the sibling
  `libp2p_handle_status` table, so it produces no sample. 2024-06-28/29 and
  2024-07-01 are partial days (2,121 rows on 06-29) and are kept as
  recorded.
- **End.** The window uses the same cut as the accepted sibling
  `xatu_libp2p_handle_status_latency_us_u32`. From 2025-04-08 ten ams3/blr1
  sentries join: the HEAD size goes from 1.17 to 1.86 MB, daily rows from
  28.5k to 87k-101k, and the footer `meta_client_name` minimum becomes
  `...ams3-mainnet-001`. Adding Amsterdam and Bangalore vantage points
  changes the arrival-delay distribution, so the window ends on 2025-04-07.
- **Schema.** One 37-column layout on every day of the window, checked from
  every footer. `slot`, `wallclock_slot` and `propagation_slot_start_diff`
  are INT32 REQUIRED, converted UINT_32, logical Int(32, unsigned).
  `meta_client_name` is a REQUIRED BYTE_ARRAY. There is one row group per
  day, with ZSTD compression. Any other column list or typing is a hard
  error.

## Download (range projection)

`download.sh` never fetches whole files. For each pinned day it does the
following:

1. Checks the HEAD `content-length` and `ETag` against `dates.tsv`, and fails
   if the object was re-exported.
2. Range-GETs the last 8 bytes, then exactly the footer.
3. Runs `scripts/xatu_gossip.py plan`, which checks the column list, the row
   count, the UINT32 typing, ZSTD, and that the footer slot min/max fall
   inside the UTC day's slots (mainnet genesis 1606824023, 12 s slots). It
   then prints the byte ranges of four column chunks.
4. Range-GETs those chunks: `propagation_slot_start_diff`, `slot`,
   `wallclock_slot`, and `meta_client_name` (used for the fleet assertion
   only). Each response must be HTTP 206 with the exact length, and
   `--max-filesize` stops a server that ignores Range.
5. Runs `scripts/xatu_gossip.py check`, which decodes all four chunks and
   asserts the following:
   - the slot range equals the footer statistics, and slots are
     non-decreasing in file order
   - every row's `meta_client_name` is one of
     `[ethpandaops/mainnet/]xatu-cl-mimicry-{sfo3,syd1}-mainnet-{001,002}`
   - every in-slot diff lies in [0, 12000)

Expected transfer: 82,946,772 bytes (chunks 81,133,232 B by footer
metadata, footers 1,810,764 B, trailers 2,776 B), out of 481,574,233 bytes
in the remote objects.

## Build

- The parquet reader is imported, not copied, from the accepted recipe:
  `datasets/xatu_mev_relay_builder_bid_value_wei_u64/scripts/xatu_pq.py`.
  Its self-test `selftest_xatu_pq.py` runs before download, build and
  verify. All four fetched columns are REQUIRED, so no extra decoder is
  needed.
- `scripts/selftest_gossip.py` builds a synthetic export in the pinned
  37-column layout, using the shared selftest's page writer
  (dictionary, RLE_DICTIONARY v1/v2 and PLAIN v1/v2 pages). It contains
  in-slot rows (0 and 11999 ms included), past-slot rows and wrapped pre-slot
  rows. The test checks that build and verify select exactly the expected
  values, and that each of the following is rejected: an in-slot 12000, an
  in-slot negative value, a foreign client, a decreasing slot, and a slot
  outside the day.
- **Selection (semantic, not a value cut).** A row is kept when `slot ==
  wallclock_slot`, meaning the sentry received the block for slot N while
  its wall clock was in slot N. The dropped rows fall into two groups:
  - Past-slot rows (`slot < wallclock_slot`): blocks of that day delivered
    in a later slot, by re-gossip or late or backfill delivery, with diffs up
    to tens of millions of ms. Probed share of a day's rows: 1.1% on
    2025-04-03, 4.4% on 2024-04-26, 10.5% on 2024-06-29, 30.0% on 2024-10-15,
    40.6% on 2024-12-01, 59.9% on 2025-02-22 and 66.4% on 2024-06-21.
  - Pre-slot rows (`slot > wallclock_slot`): the sentry received the block
    before its own clock reached the slot (4 rows on 2025-04-03). Their
    UInt32 diff wrapped to about 4.29e9, i.e. negative as INT32.

  Per-day dropped counts (past and pre separately) and fractions are written
  to `filtered/<id>/ingest_stats.json`. Kept values are never clipped or
  remapped. An in-slot diff that is negative or >= 12000 is a hard error.
- Conversion: `value = propagation_slot_start_diff`, which is already
  integer milliseconds, packed as `<H`.
- Order: parquet file order, unchanged. Slots are non-decreasing (asserted),
  so each block gives a run of up to four near-equal values, one per sentry,
  and the next slot jumps. The within-slot order is kept as exported, never
  sorted.
- Output: `samples/<id>/inslot_arrival_ms_u16/<YYYY-MM-DD>.bin`, one file
  per non-empty day, plus `index/<id>/samples.jsonl`. Index `min`/`max` are
  computed from the stored uint16 values.

Only the arrival delay is emitted. `slot`, `wallclock_slot` and the sentry
name are used for selection and checks only. Peer IDs, IPs, geo fields,
block roots and message IDs are never fetched.

## Realized output (build 2026-12-23)

- 346 samples, 9,736,765 values, 19,473,530 bytes (manifest totals match;
  verify checks them). Median 28,530 values per day; range 1,898
  (2024-06-29) to 28,740. The small days are 2024-06-28 .. 2024-07-03 (9.8k,
  1.9k, empty 06-30, 13.0k, 14.3k, 18.5k), around an upstream collection
  outage. They are kept as exported, not thinned or padded.
- Values span 0 .. 11,991 ms; 9,731 distinct values; 99.99% above 255.
- 12,726,574 source rows; 2,989,496 past-slot rows and 313 pre-slot rows
  dropped (23.5% overall; per-day min/median/max 0% / 18.8% / 66.4%).
- Kept rows per slot: 2,394,982 slots with 4, 35,436 with 3, 16,643 with 2,
  17,101 with 1, and 20 slots with 5-8 (62 repeated slot/sentry rows in
  total). Every day has all four sentries; kept rows per sentry are
  2.43-2.44M each.
- Dry run on 7 probed days (164,537 values) gave these per-day figures:

| day | rows | in-slot | dropped | p1 | p50 | p99 | max (ms) |
|---|---|---|---|---|---|---|---|
| 2024-04-26 | 22,607 | 21,617 | 4.4% | 702 | 1,966 | 3,743 | 11,643 |
| 2024-06-21 | 84,952 | 28,532 | 66.4% | 669 | 1,776 | 3,576 | 8,555 |
| 2024-10-15 | 40,220 | 28,160 | 30.0% | 771 | 1,954 | 3,798 | 7,443 |
| 2025-02-22 | 71,389 | 28,652 | 59.9% | 643 | 1,802 | 3,498 | 10,904 |
| 2025-04-03 | 27,281 | 26,985 | 1.1% | 861 | 1,901 | 3,641 | 7,690 |

  zlib -9 on the uint16 bytes compresses 1.22-1.26x.

## Caveats (read before judging)

- **Two sentry sites in one series.** sfo3 and syd1 sentries see
  systematically different delays (Sydney is farther from most proposers and
  relays). They are kept together because every slot's quartet is the
  natural record of "one block reaching the fixed vantage set". Splitting by
  sentry would produce four statistically similar sibling series.
- **Rows per slot.** The kept rows per slot are mostly 4, sometimes 1-3 (a
  sentry missed the block within the slot, or the slot was missed). On
  2024-04-26 one slot had 8 rows (two in-slot deliveries per sentry, e.g.
  two competing blocks for one slot). The `block` column is not fetched, so
  such rows are kept as recorded. Counts are recorded as
  `kept_rows_per_slot_hist` and `repeated_slot_sentry_rows`.
- **Drop share varies a lot** (1-66% of rows) with how many late or past
  deliveries the sentries logged. The kept population per day is nearly
  constant (about 28.5k) because it is tied to the slot count.
- **Xatu reuse.** Xatu already supplies 9 accepted recipes. The only libp2p
  one is `xatu_libp2p_handle_status_latency_us_u32`, which measures Status
  RPC round-trip latency in µs at u32 (request/response, a different table
  and quantity). The nearest local u16 families are
  `hf_cesnet_quicext25_ppi_inter_packet_time_ms_u16` (per-flow packet
  inter-arrival times) and `digitraffic_rata_passenger_stop_delay_seconds_i16`
  (train delays). Neither is a broadcast-arrival-after-deadline quantity.
- **Strict v2 risk.** The material is a noisy ~11-12-bit integer centred
  near 2,000 ms. The slot-quartet motif (lag-1..3 near-duplicates, then a
  jump) is its distinguishing structure.
