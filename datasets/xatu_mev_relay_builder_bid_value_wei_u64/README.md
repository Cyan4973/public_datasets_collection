# xatu_mev_relay_builder_bid_value_wei_u64

Ethereum mainnet MEV-Boost block-auction bid values, from the ethPandaOps Xatu
`mev_relay_bid_trace` public parquet exports (CC BY 4.0). One sample per beacon
slot: the `value` (wei, the builder's offered payment to the proposer) of every
distinct relay-received bid for that slot, in relay receipt-time order, as
little-endian `uint64`.

## Source and license

- Schema: <https://github.com/ethpandaops/xatu-data/blob/master/schema/mev_relay_.md>
- Files: `https://data.ethpandaops.io/xatu/mainnet/databases/default/mev_relay_bid_trace/YYYY/M/D.parquet`
  (daily, from 2024-09-13, 0.95-3.25 GB each)
- License: the xatu-data README says "This work is licensed under CC BY 4.0",
  and its License section says "Code: MIT / Data: CC BY". Attribution:
  ethPandaOps, Xatu data.

## Scope

52 pinned days: the 1st and 15th of each month, 2024-10-01 to 2026-11-15
(`dates.tsv`, each pinned by content-length and ETag; every object's
Last-Modified is the day after its date, so none were re-exported). From
each day the recipe takes the middle row group (`num_row_groups // 2`, about
820k raw rows, 36-62 interior slots in the probed footers), so the sample covers about 2 years of the
auction at one time of day per date.

Realized output (build 2026-12-15): 2,669 slot samples, 12,392,377 bids,
99,139,016 bytes, a median of 4,272 bids per slot, and 5,058,354 distinct
values. The build saw 42,211,844 raw rows; dedup cut them to about a third,
as expected. Skipped: 45 absent slots, 12 thin slots (< 100 bids), 1 slot
with a bad timestamp, and 0 slots with a value >= 2^64. Zero bids: 1,110. The most
common value is 1 gwei (1e9 wei, 2.78% of bids), followed by 1.000001e15
(0.37%), 1e8 and 1 wei. These are real placeholder or minimum bids posted by
some builders, and they are kept as recorded.

Nearest accepted family: `awsbc_eth_tx_eip1559_fee_bids_wei_i64`. That is a
different quantity: per-transaction priority fees in wei per gas (about
1e8-1e10), in on-chain transaction order. This recipe holds per-slot builder
payments to the proposer (about 1e15-1e17 wei, 50-57 bits) in relay receipt-time
order, where bids rise within each 12 s auction.

## Download (range projection)

`download.sh` never fetches whole files. Per day it:

1. checks the HEAD `content-length` and `ETag` against `dates.tsv` (fails if
   the object changed);
2. range-GETs the last 8 bytes, then exactly the footer (FileMetaData);
3. `scripts/xatu_bids.py plan` validates the schema (slot INT32, relay_name and
   builder_pubkey BYTE_ARRAY, timestamp_ms INT64, value FLBA(32), all REQUIRED,
   codec ZSTD) and prints the byte ranges of five column chunks of the middle
   row group;
4. range-GETs those chunks (each response must be HTTP 206 with the exact
   length; `--max-filesize` stops a server that ignores Range);
5. `scripts/xatu_bids.py check` decodes all five chunks and checks the row
   counts, that the slot range equals the footer statistics, and the
   32-byte values. It reports rows whose timestamp_ms is outside
   [1,726,000,000,000, 1,830,000,000,000] ms, and aborts only when such rows
   exceed 1% of the row group (a broken chunk).

Realized transfer: 216,004,309 bytes for the 52 days (footers plus five column chunks per day).

## Build

- `scripts/xatu_pq.py`: a pure-stdlib parquet column-chunk reader (Thrift
  compact, ZSTD via Python 3.14 `compression.zstd`, PLAIN dictionary pages,
  RLE_DICTIONARY and PLAIN fallback data pages v1/v2, INT32/INT64/BYTE_ARRAY/
  FLBA). It is derived from the accepted `minipq.py` readers.
  `scripts/selftest_xatu_pq.py` round-trips a synthetic ZSTD parquet that
  covers every page shape and runs before build and verify.
- Interior slots: strictly between the chosen row group's slot min and max,
  and outside every other row group's slot range. The first and last slots
  are shared with the neighbouring groups and are dropped, so every emitted
  slot is complete.
- Dedup key: `(slot, relay_name, builder_pubkey, timestamp_ms, value)`. The
  export holds about 3 copies of each bid, one per Xatu relay-monitor
  instance. In the 2025-06-01 probe, 819,668 raw rows gave 279,234 distinct
  keys: multiplicity 3 for 269,833 keys, 1 for 9,233, and 6 or 2 for 168.
  Keying on `(slot, timestamp_ms, value)` alone would give 260,958, because
  it would also merge the same bid received by two relays (for example the
  two BloXroute relays) and different builders posting the same value in
  the same millisecond. Those are separate relay records, so they are kept.
- Order inside a slot: `(timestamp_ms, value, relay_name, builder_pubkey)`
  ascending (relay receipt time, then deterministic tie-breaks).
- `value` is a UInt256 stored as 32-byte little-endian FLBA. Any slot holding
  a value >= 2^64 is skipped, never truncated (0 in the probe; max seen
  1.59e18 wei). Interior slots with fewer than 100 distinct bids are treated
  as scraper gaps and skipped. One such slot in the probe row group had 44
  raw rows; the others had 1,105-8,849 bids. Skip and absent counts per day
  are in `filtered/<id>/ingest_stats.json`.
- Slots holding any row with an implausible timestamp_ms (outside the range
  above) are skipped and counted (`skipped_bad_ts`), because their receipt
  order is undefined. Known case: 2025-02-01, slot 10965716, one Ultra Sound
  bid with `timestamp_ms = 0` (3 duplicate copies). All other rows in that
  row group lie within +7.6 s of their slot's start.
- Zero bids are kept (844 of 273,930 in the probe row group).

Only `value` is emitted. timestamp_ms, gas_used, num_tx, relay and builder
identities are other quantities, or identifiers used only as keys.

## Verify

`verify.sh` re-derives every sample with a different dedup path (full sort
plus adjacent-duplicate removal, instead of the build's set), then compares
the sample bytes and every index field (including sha256). It also checks
that the files on disk match the index, that the manifest totals and skip
counts match, and that output stays under the 1 GB cap. It rejects constant
samples, a single value filling >= 80% of the series, fewer than 1,000
distinct values, and below-floor output.

## Probe record (2026-12-15)

2025-06-01 row group 64: 129 row groups, 105,479,404 rows in the file.
Slots 11829831..11829886, 54 interior slots, 52 emitted, 1 absent, 1 thin.
273,930 bids, median 5,655 bids per slot, 126,143 distinct values, top-value
share 0.31%. Pages: 5 dictionary, 6 dictionary-encoded and 21 PLAIN-fallback
v1 data pages.
