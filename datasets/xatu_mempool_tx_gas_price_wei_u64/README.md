# xatu_mempool_tx_gas_price_wei_u64

Ethereum mainnet public-mempool fee bids, from the ethPandaOps Xatu
`mempool_transaction` public parquet exports (CC BY 4.0). One sample per UTC
day: the `gas_price` (wei per gas) of every pending-transaction observation
recorded by the single Amsterdam (`ams3`) Xatu sentry that day, in stored
(event time) order, as little-endian `uint64`.

## Source and license

- Schema: <https://github.com/ethpandaops/xatu-data/blob/master/schema/mempool_.md>
  (`gas_price` `UInt128`, "The gas price of the transaction in wei"; mainnet
  availability 2023-03-03 to present)
- Files: `https://data.ethpandaops.io/xatu/mainnet/databases/default/mempool_transaction/YYYY/M/D.parquet`
  (daily; 84-520 MB for the pinned days, GBs for 2025-2026 days)
- License: the xatu-data README says "This work is licensed under CC BY 4.0",
  and its License section says "Code: MIT / Data: CC BY". Attribution:
  ethPandaOps, Xatu data.

## Semantics

`gas_price` is what the sentry's go-ethereum-style decoder reports as
`tx.GasPrice()`: for legacy and EIP-2930 (type 0/1) transactions the gas
price, for EIP-1559 (type 2) transactions the **max-fee cap** (`gas_fee_cap`),
i.e. the most the sender is willing to pay per gas, not the price actually
paid. The rows are mempool observations: wallet and bot bids, including
replacements, re-broadcasts and transactions that were never included.

`gas_tip_cap` and `gas_fee_cap` are null in every pinned export. The `type`
column is null before about mid-September 2023: all 6,910,750 rows are null
on 2023-08-15, 67,351 on 2023-09-22, and 0-3 from 2023-10-15 on. Legacy and
type-2 rows therefore cannot be separated over the whole window, so the
recipe never splits them. The series is the single bid quantity that the
mempool exposes.

## Scope

49 pinned days: the 1st, 8th, 15th and 22nd of each month, from 2023-03-08
(the first such day after the table starts on 2023-03-03) to 2024-03-08 (the
last such day before the Dencun upgrade on 2024-03-13). `dates.tsv` records,
for each day, the content-length, ETag, Last-Modified, footer length and
SHA-256, rows, row groups, planned chunk bytes and the Amsterdam sentry name,
as produced by `discover.sh` on 2026-12-24. The pinned objects were last
re-exported on 2025-04-29 (2023-03-08..2023-06-22, 18 days) and 2024-08-07
(the other 31).

Only pre-Dencun days are used. After 2024-03-13 base fees, and with them the
fee caps, dropped by about an order of magnitude to around 1-10 gwei, which
straddles 2^32 and is a different scale regime.

Sentry selection: each day must contain exactly one `meta_client_name` with
the substring `ams3`, equal to the pinned name, or the run is fatal. The name
was `xatu-sentry-ams3-mainnet-mimicry-001` up to 2023-07-15 and
`xatu-sentry-ams3-xatu-mimicry` from 2023-07-22. The other sentries (sfo3 and
syd1, plus jnb, scl and tlv from late 2023) see largely the same
transactions. They are excluded rather than mixed in, so the series is one
observer's view. The ams3 share of the rows was 36% on 2023-04-15 (3
sentries) and about 16-20% in 2023-12..2024-03 (6 sentries).

Rows are **not** deduplicated: each row is one observation event. In the
2023-04-15 row group 2 probe (126,064 ams3 rows, `hash` fetched once for the
probe only), 6,389 rows (5%) were re-sightings of an already-seen tx hash
hours later, and there were 0 exact duplicate rows.

Realized output (build of 2026-12-24): 49 samples, 75,731,208 values,
605,849,664 bytes, from 304,396,449 file rows (ams3 share 24.9%). Per day
432,320 (2023-03-22) to 2,928,685 (2024-02-22) values, median 1,689,116;
105k-357k distinct values per day; 54-86% of values >= 2^32; top-value share
4.7-24.9% (worst: 12 gwei on 2023-04-01); 468 zeros overall. 303 values
>= 2^64 were dropped, all on 2023-04-08 (0.039% of that day's ams3 rows:
absurd UInt128 fee caps); no other day has any. Across all days the most
common values are 1, 3, 10, 5 and 102 gwei.

## Download (range projection)

`download.sh` never fetches whole files. Per day it:

1. checks the HEAD `content-length` and `ETag` against `dates.tsv`;
2. range-GETs exactly the pinned footer range and checks its SHA-256 (this
   pins every chunk offset and length), then re-checks rows, row groups and
   planned chunk bytes;
3. range-GETs the `gas_price` and `meta_client_name` column chunks of every
   row group (each response must be HTTP 206 with the exact length;
   `--max-filesize` stops a server that ignores Range);
4. `scripts/mempool_gp.py check` decodes all chunks. It checks row counts,
   16-byte values and exactly one `ams3` sentry equal to the pin, requires at
   least 100,000 ams3 rows, and fails if more than 0.1% of values are
   >= 2^64.

Planned transfer: 644,141,281 bytes for the 49 days (footers plus chunks;
3.7 MB/day in 2023-03, 30-35 MB/day in 2024-02/03).

## Build

- `scripts/xatu_pq.py`: a pure-stdlib parquet column-chunk reader (Thrift
  compact, ZSTD via Python 3.14 `compression.zstd`, PLAIN dictionary pages,
  RLE_DICTIONARY and PLAIN fallback data pages v1/v2, INT32/INT64/BYTE_ARRAY/
  FLBA, REQUIRED columns only). It is copied from the accepted
  `xatu_mev_relay_builder_bid_value_wei_u64` recipe. The `gas_price`
  dictionary overflows mid-chunk, which produces PLAIN fallback pages: the
  2023-04-15 pages were 6 dictionary, 8 dictionary-encoded and 11 PLAIN.
- `scripts/selftest_xatu_pq.py` round-trips a synthetic ZSTD parquet. It
  covers every page shape for INT32, BYTE_ARRAY sentry names and FLBA(16)
  UInt128 values, including one value with a nonzero upper half. It also
  checks that the build and verify keep-paths agree. It runs before
  download, build and verify.
- Both columns are REQUIRED (repetition 0, `null_count` 0), so the pages
  carry no definition levels.
- Byte order was checked on real values. On 2023-04-15 the first row is
  `0b45c5a005000000 0000000000000000`, which decodes little-endian to
  24,172,119,307 wei (about 24 gwei, a plausible April 2023 base fee).
  The upper 8 bytes were zero on all 1,016,914 rows of that row group.
- Conversion: `int.from_bytes(v, "little")`, kept if < 2^64 (larger values
  are dropped and counted, never truncated), packed as `<Q` in file row order
  (row group 0..N-1). Output: `samples/<id>/gas_price_wei_u64/<YYYY-MM-DD>.bin`.
  Per-day statistics (kept rows, distinct values, top value share, share
  >= 2^32, gwei multiples, page kinds) go to `filtered/<id>/ingest_stats.json`
  and the index.

## Verify

`verify.sh` re-derives every day through a different selection path. It
builds an index-based mask for the sentry rows and splits each value with
`'<QQ'` into lower and upper halves, instead of the build's `zip` and
`int.from_bytes`. It then compares the sample bytes, every index field
(including sha256) and the per-day ingest stats, checks that files on disk
match the index, and checks the manifest totals and the 1 GB cap. It rejects
any day with fewer than 100,000 values or fewer than 1,000 distinct values,
or where one value fills 80% or more of the day, as well as more than 0.1%
of values >= 2^64 overall, and any pinned day on or after 2024-03-13.

## Probe record (2026-12-24)

2023-04-15 (3 row groups, 2,390,132 rows): 856,089 ams3 values, 108,449
distinct, 67.9% >= 2^32, 52.7% exact multiples of 1 gwei, 47 zeros, max
9,347,791,129,028 wei. The top value is 12 gwei at 17.8% of the day (a spam
burst), followed by 1 gwei (13.5%), 5 gwei, 1.3 gwei and 22 gwei.

Strict v2 feature-only pre-check on that one day against the 1,316 entries of
the 64-bit library: the nearest family is at fdist 0.304 (a CityGML easting
f64 series), then the SEC FSD share counts at 0.32. The clone threshold is
fdist < 0.15. `awsbc_eth_tx_eip1559_fee_bids_wei_i64`,
`xatu_mev_relay_builder_bid_value_wei_u64` and
`xatu_execution_block_base_fee_per_gas_wei_u64` are not among the nearest ten.
The full gate runs at build time.

Full `zlsim.py gate` on the built recipe (2026-12-24): verdict OK, no
redundant series, no fill or interleave warnings. Own trained ratio 4.51
(top op `zl.sparse_num`), mode share 0.155. The nearest neighbour is SEC FSD
shares-authorized i64 at fdist 0.318 / d_bf 0.615; no neighbour is within
the 0.15 fdist clone threshold.

## Nearest families

- `awsbc_eth_tx_eip1559_fee_bids_wei_i64`: on-chain EIP-1559
  `max_priority_fee_per_gas` tips (about 10x smaller, included transactions
  only, block order).
- `xatu_mev_relay_builder_bid_value_wei_u64`: per-slot builder payments to
  proposers (1e15-1e17 wei).
- `xatu_execution_block_base_fee_per_gas_wei_u64`: one protocol-set base fee
  per block (smooth, EIP-1559 update rule).
- `flashbots_mempool_dumpster_inclusion_delay_ms_i32`: a different archive
  and quantity (inclusion delay).

This recipe is new content in a known modality (fee bids): total gas price
or fee cap, legacy and type-2 mixed, from public-mempool arrival order
including never-included bids.
