# xatu_execution_tx_gas_used_u32

Ethereum mainnet **per-transaction receipt gas used** (gas units), from the
ethPandaOps Xatu public parquet export of `canonical_execution_transaction`
(CC BY 4.0). One sample per upstream 1000-block partition file: the
`gas_used` of every transaction in those blocks, in block and
`transaction_index` (execution) order, as little-endian `uint32`.

## Source and license

- Schema: <https://github.com/ethpandaops/xatu-data/blob/master/schema/canonical_execution_.md>
  (`gas_used UInt64`, "The transaction gas used, as the receipt charges it").
- Files: `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_transaction/1000/<C>.parquet`
  (blocks C..C+999, 23-77 MB, one row group, ClickHouse v24.2, ZSTD) and
  `.../canonical_execution_block/1000/<C>.parquet` (58-136 KB).
- License: the xatu-data README says "This work is licensed under CC BY 4.0"
  and, in its License section, "Code: MIT / Data: CC BY". Attribution:
  ethPandaOps, Xatu data. Same host and license as the accepted
  `xatu_beacon_validator_balances_gwei_u64` and
  `xatu_mev_relay_builder_bid_value_wei_u64`.

## Scope

130 partitions pinned in `partitions.tsv` (size + ETag of both files, pinned
2026-12-16 by `discover.sh`, which only makes HEAD and footer requests). They are
evenly spaced over the proof-of-stake era:

- start: chunk 15,538,000, the first chunk entirely after the Merge (first PoS block
  15,537,394), at 2022-09-15 08:46 UTC;
- end: chunk 26,400,000 (2026-11-12). That leaves a month of margin before the newest
  exports, which upstream may still be writing (e.g. the 26,000,000 transaction
  file's Last-Modified is two weeks after its block file's, and the newest
  files were modified on the day of the probe).
- Rule: `target_k = 15,538,000 + round(k * 10,862,000 / 129 / 1000) * 1000`,
  then the first chunk at or after the target whose transaction export is at least 1 MB
  and whose footer `block_number` statistics span exactly C..C+999. One
  target moved: 23,285,000 became 23,296,000. Upstream holds empty 669-byte exports for
  23,285,000-23,292,000 and partial ones for 23,293,000-23,295,000 (an Xatu
  gap in 2025-09).

Expected output, from the footers of all 130 pinned files: 25,512,436 values,
102,049,744 bytes, a median of 168,906 transactions per partition, ranging from
114,999 (17,559,000, 2023-06) to 490,466 (24,969,000, 2026-04).

### Regime and homogeneity

There is one quantity (receipt gas, integer gas units), one chain, and one
protocol era (PoS). Changes inside the window are protocol parameter changes
that do not change what the value means:

- The block gas limit went from 30M to 36M (2025-02), 45M (2025-07) and 60M
  (2025-11).
- Pectra (2025-05) added EIP-7623, a calldata floor price, and EIP-7702
  transactions.
- Fusaka (2025-12) added EIP-7825, which caps a transaction at 2^24 gas, so
  from then on no value exceeds 16,777,216. Before it, values >= 2^24 were already
  rare (172 of 1.15M in the probes).

The window stops before any EIP-8037 (Glamsterdam) accounting. The schema says
that after EIP-8037 the block `gas_used` is max(execution, state) and no longer
the sum of the receipts. Every partition is checked for the pre-8037 identity
`block.gas_used == sum(tx.gas_used)`. It held for every probed chunk up to
26,630,000 (2026-12-14), so mainnet had not switched by the end of the window.

Only `gas_used` is emitted. `gas_limit`, `gas_price` and the fee columns are
different quantities and are not fetched. Fee bids are already covered by
`awsbc_eth_tx_eip1559_fee_bids_wei_i64`, a different archive and quantity (wei per
gas, not gas units).

## Download (range projection)

Per partition, `download.sh`:

1. checks the HEAD `content-length` and `ETag` of the transaction file against
   the pins (fails if the object changed);
2. range-GETs the last 8 bytes, then exactly the footer;
3. `scripts/gasused.py plan` validates the schema (`block_number`,
   `transaction_index` and `gas_used` all REQUIRED unsigned INT64, ZSTD) and
   prints the column chunk ranges of every row group;
4. range-GETs those chunks. Each response must be HTTP 206 with the exact length,
   and `--max-filesize` stops a server that ignores Range;
5. fetches the whole block file, which must match the pinned size and have
   md5 equal to the pinned single-part ETag;
6. `scripts/gasused.py check` decodes everything and runs the semantic checks
   below.

The expected transfer is about 90.5 MB: 82.6 MB of column chunks and footers, plus
7.9 MB of block files. The 130 transaction objects total about 6.7 GB.

## Build

- `scripts/xatu_pq.py` is the pure-stdlib parquet column-chunk reader copied from the
  staging `xatu_execution_block_base_fee_per_gas_wei_u64`. That reader is itself the accepted MEV
  recipe's reader extended with OPTIONAL columns and definition levels (any null is fatal).
  `scripts/selftest_xatu_pq.py` round-trips synthetic ZSTD parquet covering
  dictionary, RLE/bit-packed, PLAIN fallback, v1/v2 and OPTIONAL pages, and runs before
  download, build and verify.
- Row order: within a block the export is **not** in `transaction_index` order
  (it looks hash-ordered). Rows are therefore sorted by `(block_number,
  transaction_index)`, which gives the on-chain execution order. Per block,
  `transaction_index` must be exactly 0..n-1.
- Completeness: for each of the 1000 blocks, the header `gas_used` from the block
  file must equal the sum of that block's receipt `gas_used`. Blocks with no
  transactions must have `gas_used` = 0. A probe found 19 such empty blocks in
  15,538,000, right after the Merge, and 0-1 in later partitions.
- Range: every value must satisfy `21000 <= v < 2^32`, else the build fails.
  Values are never clipped or skipped.
- Decoded min/max must equal the footer statistics of every column chunk.
- Output: `samples/<id>/tx_gas_used_u32/blocks_<C>.bin`, the index with block range,
  block times, empty blocks, min/max, the count of 21000 values and sha256,
  and `filtered/<id>/ingest_stats.json` with per-partition stats, the 21000
  share, and the counts of values >= 2^16 and >= 2^24.

## Verify

`verify.sh` re-derives every sample independently. It places each value at
`[block][transaction_index]` with no sort, which requires each slot to be filled
exactly once, and re-checks the block identity. It then compares the bytes, sha256
and every index field, checks that the files on disk equal one sample per pinned
partition, and checks the manifest totals and ingest stats. It rejects samples with
fewer than 1,000 distinct values, a single value filling >= 80% of the series,
below-floor output, and output above 1 GB.

## Probe record (2026-12-16)

Eight partitions were decoded end to end, all `check ok` with one row group and
3 dictionary + 3 dictionary-encoded v1 pages:

| chunk | first block time (UTC) | tx | share of 21000 | max |
|---|---|---|---|---|
| 15,538,000 | 2022-09-15 | 195,074 | 0.357 | 26,770,024 |
| 17,559,000 | 2023-06-25 | 114,999 | 0.313 | 25,560,333 |
| 20,085,000 | 2024-06-13 | 165,667 | 0.330 | 24,151,104 |
| 22,611,000 | 2025-06-01 | 190,605 | 0.308 | 11,509,457 |
| 23,000,000 | 2025-07-26 | 191,674 | 0.395 | 28,552,786 |
| 23,874,000 | 2025-11-25 | 213,708 | 0.300 | 37,899,412 |
| 25,137,000 | 2026-05-20 | 268,690 | 0.263 | 14,873,609 |
| 26,630,000 | 2026-12-14 | 274,113 | 0.308 | 16,013,843 |

On six of them, the offline build and verify gave 1,148,743 values, 177,749
distinct, a top value of 21000 at 30.8% (well under the 80% fill limit), 32.5% of
values >= 2^16, and 172 values >= 2^24. Most values sit in 15-24 bits. The top
byte of the uint32 is almost always zero, but uint32 is the narrowest standard
width that holds the range.
