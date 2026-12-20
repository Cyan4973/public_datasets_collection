# xatu_execution_erc20_usdc_transfer_value_u64

Ethereum mainnet **USDC transfer amounts**, in token base units (USDC has 6
decimals, so 1 = 0.000001 USDC). They come from the ethPandaOps Xatu public
parquet export of `canonical_execution_erc20_transfers` (CC BY 4.0). Rows are
filtered to the Circle USDC proxy `0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48`.
Each sample is one upstream 1000-block partition file: the `value` of every USDC
`Transfer` log in those blocks, in on-chain `(block_number, log_index)` order,
stored as little-endian `uint64`.

## Source and license

- Schema: <https://github.com/ethpandaops/xatu-data/blob/master/schema/canonical_execution_.md#canonical_execution_erc20_transfers>
  (`value UInt256`, `erc20 String`, `log_index UInt64`, `updated_date_time DateTime`).
  The page says the table should be queried with `FINAL`, because it is a
  ReplacingMergeTree.
- Files: `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_erc20_transfers/1000/<C>.parquet`
  hold blocks C..C+999. They are 4-22 MB, with one row group and ZSTD compression.
- License: the xatu-data README says "This work is licensed under CC BY 4.0",
  and its License section says "Code: MIT / Data: CC BY". Attribution:
  ethPandaOps, Xatu data. The five accepted Xatu recipes use the same host and
  license, on different tables and quantities.

## Scope

`partitions.tsv` pins 302 partitions by size, ETag and Last-Modified.
`discover.sh` pinned them on 2026-12-20, using only HEAD and footer requests.

- Rule: targets T_k = 11,000,000 + 50,000·k for k = 0..308 (2020-10-06 to
  2026-11-12). For each target, `discover.sh` takes the first chunk C ≥ T_k whose
  export meets three conditions:
  - its footer is valid;
  - it has at least 10,000 rows;
  - its `block_number` statistics span exactly C..C+999.

  If no chunk qualifies within T_k..T_k+39,000, the target is skipped.
- Upstream gaps hold empty 383-byte or partial exports:
  - 20,800,000-20,832,999: target 20,800,000 moved to 20,833,000;
  - 23,100,000-23,125,999: target 23,100,000 moved to 23,126,000;
  - about 23,280,000-23,667,999: the 7 targets from 23,300,000 to 23,600,000
    were skipped, and target 23,650,000 moved to 23,668,000.
- Three targets moved by 1,000 blocks because their first or last block holds no
  ERC-20 row: 11,750,000, 12,850,000 and 14,500,000.
- Why start at 11,000,000: USDC launched in 2018 (block 6,082,465), but its
  2018-2019 volume was thin. From late 2020 on, every probed partition holds
  thousands of USDC transfers.
- Why stop at 26,400,000: it leaves a margin before the newest exports. It is
  also well before any Glamsterdam/EIP-7708 rows. Those are ETH-transfer logs
  that the schema says pre-migration exports could hold on chains past
  Glamsterdam, and the USDC address filter would exclude them in any case.
- Planned transfer: 499,677,704 bytes, from the pinned footers in
  `partitions_footer.tsv`. That is about 1.65 MB per partition, and the 302
  objects total about 3.3 GB. The footers report 64,550,068 rows over all
  tokens. Realized build (2026-12-20): 302 samples, 0 dropped partitions,
  7,703,397 USDC values (11.9% of all-token rows), 61,627,176 bytes. Per
  partition: 3,986-135,674 values (median 10,544.5); 2,977,687 distinct values
  overall; 16.5% of values exceed 2^32; maximum 780,000,000,000,000 (50 bits,
  $780M). Downloaded 499,842,935 bytes in 871 s.

### Homogeneity

The series covers one token contract, one unit (1e-6 USDC), one event type
(ERC-20 `Transfer`) and one chain.

- Excluded tokens:
  - USDT is a sibling 6-decimal stablecoin, but it is a different contract and
    has different flows.
  - WETH and other 18-decimal tokens would overflow `uint64` and use a
    different lattice.
  - Spam tokens dominate the raw row counts.
- What USDC amounts contain:
  - about 25% whole-dollar multiples;
  - DEX multi-hop legs, which repeat identical amounts in adjacent logs;
  - zero-amount transfers, mostly address-poisoning spam: 7.5% of all values.
    They are kept, because they are on-chain values. They come in waves: 35
    partitions have more than 10% zeros, 8 have more than 20%, and the worst are
    22,300,000 (64.3%), 22,350,000 (52.6%), 16,600,000 (38.3%) and 16,650,000
    (34.8%). Verify's ceiling is 80% for any single value per sample;
  - per-partition maxima of 42-50 bits.

## Download (range projection)

For each partition, `download.sh`:

1. checks the HEAD `content-length` and `ETag` against the pins, and fails if the
   object changed;
2. range-GETs the last 8 bytes, then exactly the footer;
3. runs `scripts/usdc.py plan`, which validates the schema and prints the column
   chunk ranges. Both export generations are accepted:
   - ClickHouse v24.2: `updated_date_time` UInt32 seconds, `erc20` plain BYTE_ARRAY;
   - ClickHouse v25.3, seen from 22,200,000: `updated_date_time`
     TIMESTAMP(MILLIS), `erc20` STRING.

   `block_number` and `log_index` must be REQUIRED unsigned INT64, and `value`
   must be FLBA(32). The footer's `block_number` range must be exactly C..C+999;
4. range-GETs the `updated_date_time`, `block_number`, `log_index`, `erc20` and
   `value` chunks. Each response must be HTTP 206 with the exact length, and
   `--max-filesize` stops a server that ignores Range. Addresses and hashes are
   never fetched;
5. runs `scripts/usdc.py check`, which decodes the chunks, de-duplicates, filters
   and range-checks, as described under Build.

## Build

- `scripts/xatu_pq.py` is copied unchanged from the accepted
  `xatu_beacon_withdrawal_amount_gwei_u64`. It is a pure-stdlib parquet
  column-chunk reader: Thrift compact, ZSTD via `compression.zstd`,
  PLAIN/RLE_DICTIONARY, and v1/v2 pages.
- `scripts/selftest_xatu_pq.py` keeps that recipe's synthetic reader tests. It
  replaces the withdrawal-specific cases with `usdc_cases()`, which covers:
  - a file shaped like the erc20 export (unsigned INT32 timestamp, INT64 keys,
    dictionary BYTE_ARRAY address, FLBA(32) values up to 2^200);
  - planted duplicates and shuffled rows;
  - the UInt256 → uint64 narrowing (accepts 2^64-1; rejects 2^64, high bytes,
    big-endian and bad lengths);
  - fatal cases: overflow, a case-variant address, and conflicting duplicates.

  It runs before download, build and verify.
- De-duplication: rows of all tokens are grouped on `(block_number, log_index)`.
  The newest `updated_date_time` wins, and duplicates with equal timestamps must
  be identical, or the build fails. Dropped rows are counted per partition, both
  overall and for USDC, in the build log and in
  `filtered/<id>/ingest_stats.json`. The realized build found no duplicate
  keys in any of the 302 partitions.
- Filter: `erc20` must equal the exact stored string
  `0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48` (lowercase, `0x`, 42
  characters). The build fails if any dictionary entry matches only
  case-insensitively.
- Narrowing: the 32-byte value is read little-endian, and any non-zero byte in
  the high 24 bytes is fatal.
- Order: the export is ordered by block, but not by log inside a block. Rows are
  sorted by `(block_number, log_index)`.
- Floor: a partition with fewer than 1,000 USDC transfers would be dropped and
  recorded in `ingest_stats.json` under `dropped_partitions`. None was dropped:
  the smallest partition (17,150,000) has 3,986.
- Completeness proxies: the footer block range must be exactly C..C+999, and at
  least 900 of the 1000 blocks must carry ERC-20 rows (realized: 945-1000).
- Output: `samples/<id>/usdc_transfer_value_u64/blocks_<C>.bin`, plus an index
  holding the block range, min, max, zero count, dropped duplicates and sha256.

## Verify

`verify.sh` re-derives every sample on a separate code path:

- a single pass into a newest-wins dictionary keyed by `(block, log_index)`;
- a walk over blocks C..C+999 that visits log indices in ascending order;
- full 256-bit integer conversion, required to be < 2^64.

It applies the same < 1,000 drop rule, then compares bytes, sha256, every index
field, manifest totals and ingest stats. It rejects:

- samples with fewer than 200 distinct values;
- samples where one value fills ≥ 80%;
- output with fewer than 10,000 distinct values overall;
- below-floor output, and output above 1 GB.

## Author-phase probe record (2026-12-20)

- Byte order and completeness were checked on-chain. For 7 blocks, every USDC
  `Transfer` log from `eth_getLogs` on the public RPC `eth.drpc.org` matched the
  decoded rows exactly, in count, `log_index` and amount: 21,000,000 (11 logs),
  11,000,500 (4), 16,000,777 (6), 22,150,500 (20), 22,200,500 (25),
  23,950,123 (21) and 26,400,500 (33). If the bytes were read big-endian, the
  high 24 bytes would be non-zero for 99.8% of rows.
- Offline build and verify on 7 partitions:

| chunk | rows (all tokens) | USDC | distinct | max bits | ≥ 2^32 |
|---|---|---|---|---|---|
| 11,000,000 | 144,981 | 4,059 | 2,794 | 45 | 18.7% |
| 16,000,000 | 89,149 | 9,105 | 5,359 | 49 | 24.9% |
| 21,000,000 | 202,072 | 7,710 | 4,823 | 46 | 24.8% |
| 22,150,000 | 307,626 | 20,415 | 11,398 | 46 | 16.2% |
| 22,200,000 | 132,136 | 16,106 | 9,382 | 47 | 19.8% |
| 23,950,000 | 344,016 | 50,647 | 25,149 | 49 | 8.6% |
| 26,400,000 | 434,923 | 97,275 | 47,845 | 47 | 14.9% |

  Together: 205,317 values, 102,061 distinct. The top value is 0, at a 6.1%
  share; whole-dollar amounts are 25.0%. No duplicates were found. On
  26,400,000, raw u64 compresses 2.41x with zlib -9 and 2.97x with xz.
