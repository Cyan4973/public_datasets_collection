# xatu_execution_block_base_fee_per_gas_wei_u64

Ethereum mainnet **EIP-1559 protocol base fee per gas** (wei) of every canonical
block from the London fork (block 12,965,000, 2021-08-05 12:33:42 UTC) to the
last block of 2023 (block 18,908,894). One sample per UTC calendar month of block
time (29 samples), values in block order as little-endian `uint64`.

- Source: ethPandaOps Xatu public parquet exports, table
  `default.canonical_execution_block`, 1000-block chunks
  `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_block/1000/<C>.parquet`
  ([schema page](https://github.com/ethpandaops/xatu-data/blob/master/schema/canonical_execution_.md)).
- License: CC BY 4.0 for the data. The xatu-data README says "This work is licensed under CC BY 4.0" and
  "License: Code: MIT; Data: CC BY". Same host and license as the accepted
  `xatu_beacon_validator_balances_gwei_u64` and `xatu_mev_relay_builder_bid_value_wei_u64`.

## Quantity

`base_fee_per_gas` comes from the execution block header. Consensus sets it
deterministically from the parent block:
`b[n+1] = b[n] + b[n]*(gas_used[n]-target[n])/target[n]/8` in integer arithmetic,
where target = gas_limit//2. Each step changes it by at most 1/8 (plus a ~1e-7 integer
slack when the parent gas limit is odd and the parent block is completely full), which makes it a
multiplicative integer random walk. It starts at exactly 1 gwei at London, spikes
into the hundreds and thousands of gwei during congestion (NFT mints, the
2022 crashes, the 2023 memecoin season) and sits at 10-30 gwei in calm periods.
The window stops at 2023-12 on purpose: from 2024 (Dencun and after) base fees
often fall below 4.29 gwei (2^32 wei), a different, lower regime that is not
mixed in here.

This is not the same material as `awsbc_eth_tx_eip1559_fee_bids_wei_i64`. That
recipe holds user-signed per-transaction fee *bids* (max fee, priority fee, round-gwei
lattice, heavy tail). This recipe holds the protocol-computed per-block price.

## Files

- `months.tsv`: pinned first and last block of each UTC month (2021-08 starts at
  London). I found the boundaries in the author phase from chunk footer
  `block_date_time` statistics plus one full boundary chunk per month. Block
  18,908,895 (2024-01-01 00:00:11 UTC) is the first block of 2024.
- `download.sh` fetches the 5,944 whole chunks 12965000 .. 18908000 (about 55-70 KB
  each, about 380 MB in total). It runs one sequential curl process per batch of 200
  (a kept-alive connection), pauses between batches, and skips chunks already
  accepted (`<C>.parquet` + `<C>.sum`). It retries rejected or missing chunks on
  up to 8 passes. Per-chunk checks:
  - HTTP 200, and size equal to Content-Length.
  - ETag equal to md5(body). The objects are single-part uploads, so the ETag is the MD5.
  - Spot pins for chunks 12965000, 15000000 and 18908000.
  - A full semantic decode: schema, 1000 rows, `block_number` exactly C..C+999,
    increasing timestamps, non-null base fee within [8, 2^63), the 1/8 step bound
    (with integer slack, see below),
    and 1 gwei at London.

  The realized sizes, MD5s and Last-Modified dates go to
  `downloads/<id>/chunks.tsv`.
- `build.sh` streams the chunks in block order and cuts the stream at the pinned
  month boundaries. It asserts contiguity (strictly +1, no gaps or duplicates),
  in-month timestamps, the previous month's end, and the step bound. It writes
  `samples/<id>/base_fee_per_gas_wei_u64/month_<YYYY-MM>.bin`, the index, and
  `filtered/<id>/ingest_stats.json`, which records per-month min, max, values below
  2^32 and the largest relative step. The 105 blocks of 2024 at the end of chunk
  18908000 are discarded and counted.
- `verify.sh` re-derives the months independently. It groups each block by the UTC
  month of its own timestamp and requires the result to equal `months.tsv`. It
  cross-checks each chunk's decoded base-fee min and max against the parquet footer
  statistics. It checks the step bound over the whole window, including chunk and
  month boundaries, and a minimum above 7 wei. It compares bytes, sha256 and index
  fields, the manifest totals and the ingest stats, and rejects constant samples or
  samples with fewer than 1000 distinct values.
- `scripts/xatu_pq.py` is the pure-stdlib parquet reader copied from the accepted MEV
  recipe and extended for OPTIONAL (Nullable) columns: it decodes definition levels
  (length-prefixed in v1, header-sized in v2) and treats any null as fatal.
  `scripts/selftest_xatu_pq.py` covers the extension on synthetic chunks. Valid
  OPTIONAL v1 and v2 pages must decode exactly. These must be rejected: nulls in v1 RLE,
  v1 bit-packed and v2 level sections; a footer null_count > 0; a REPEATED column.

## Expected scope

29 samples (2021-08 is partial, starting at London), 5,943,895 values,
47,551,160 bytes. Monthly sizes run from 171,427 blocks (2021-08) to about 223k blocks.
The values are almost all 33-42 bits. Only the first blocks after London (1 gwei,
rising) and a few calm stretches fall below 2^32; the share is reported by
build and verify.

## Notes

- The probe card quoted chunk 15000000 base-fee statistics as 8,825,986,322 / 63,074,906,317.
  The real footer statistics, which my decoder reproduces, are
  8,826,010,898 / 63,073,595,597.
- The exact EIP-1559 recurrence cannot be re-checked, because `gas_limit` is not
  exported (an assumed 15M target matches only part of the blocks). The 1/8 step
  bound is checked instead, with the protocol's integer slack: for an odd parent gas limit a
  full block uses 2*target+1 gas, so the step can exceed 1/8 by 1/(8*target). The first full
  download rejected four real chunks on a strict 1/8 check (blocks 13340850, 13759486,
  14634664, 14760022). A public RPC confirmed the values (e.g. 13340849: gas_used = gas_limit
  = 29,970,677, base fee 64,183,419,934 -> 72,206,347,961). The check is now
  `8*|step| <= prev + prev // 10,000,000`, which tolerates any target of 10M gas or more.
