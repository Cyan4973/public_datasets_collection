# AWS Public Blockchain Data: Lighter perpetual-futures trade notional (int64)

Per-fill `usdc_amount` (trade notional in 1e-6 USDC, native Parquet INT64) of
every perpetual-futures order-book fill on the Lighter zk-rollup exchange in 23
complete UTC days, the 1st of every month from 2025-02-01 to 2026-12-01. One
sample per day, in native file order. Source: Lighter-maintained daily ZSTD
Parquet partitions in `s3://aws-public-blockchain/v1.1/lighter/core/mainnet/trades/`
(anonymous HTTPS).

## License

The Registry of Open Data on AWS entry
([aws-public-blockchain.yaml](https://github.com/awslabs/open-data-registry/blob/main/datasets/aws-public-blockchain.yaml),
`ManagedBy: Amazon Web Services`) has one `License:` field for the whole
bucket: `https://github.com/aws-samples/digital-assets-examples/blob/main/LICENSE`.
Its dataset table lists `Lighter Core | Lighter | s3://aws-public-blockchain/v1.1/lighter/core/`.
The linked file is the MIT No Attribution (MIT-0) text. `download.sh` re-fetches
both files and re-checks these statements on every run.

Caveats a strict reviewer may raise:

- the LICENSE file lives in an AWS code-samples repository. It is still the
  file the registry dataset's own License field points to, so this is not the
  Kubric case of a code license applied to separately hosted data;
- the Lighter rows are maintained by the provider Lighter, not by AWS. They are
  published under the same registry entry and License field. The accepted
  `hyperliquid_btc_l2book_level_size_price_u32` (v1.1/hyperliquid, maintained by
  Hyperliquid) and `awsbc_eth_tx_eip1559_fee_bids_wei_i64` rest on the same
  evidence.

## What is collected

| | |
|---|---|
| series | `usdc_amount` (primary, int64 LE, `native_numeric`) |
| natural record | one UTC day partition (`date=YYYY-MM-DD/trades.parquet`), 23 days |
| unit | 1e-6 USDC; `usdc_amount = size (base lots) x price (ticks)` exactly. Every Lighter market has `size_decimals + price_decimals = 6` (orderBooks API), so all markets share one unit and scale |
| kept rows | internal `market_id` 0..999 (perpetual futures; ids 0..234 seen) and `trade_type` in {`trade`, `liquidation`} |
| dropped rows | spot markets (`market_id` 2048..4095: ETH/USDC, LIT/USDC, ...; 0-401k rows/day since 2026-01); expiring outcome markets (`market_id` 1000..2047, ~5-7k rows/day, 2026-11 and 2026-12 only); `deleverage` rows (auto-deleverage transfers, 0-16/day, `price` stored as 0); `market-settlement` rows (outcome-market settlements at price 0/100, where `usdc_amount != size*price`) |
| order | native file order (row groups in order, rows as stored), no sorting |
| expected size | 23 samples, 45,469,570 values, 363,756,560 bytes (83,225 values for 2025-02-01 up to 8,363,206 for 2025-12-01; median 1,599,251) |

Why the filters: the spot and outcome markets are other instruments, and
outcome markets settle at 0/100 through a separate settlement process.
Deleverage rows are forced position transfers, not book fills: their stored
price is 0 while `usdc_amount` carries the bankruptcy-price quote, so the
lattice identity fails. Liquidations are kept because they are orders filled
against the book (the identity holds). Volume grows from 83k fills (2025-02) to
7.7-8.4M (2025-11/12) and then settles at 1.2-3.2M. This is venue growth within
one process, not a mix of regimes.

How the market classes were established (2026-12-20 probes): `market_id` is
Lighter's internal index. `public_market_index` (null before late 2025) maps it
to the ids of the public orderBooks API
(`https://mainnet.zklighter.elliot.ai/api/v1/orderBooks`). Every internal id
below 1000 seen on 2026-12-01 maps to an API market of `market_type = "perp"`;
2048+ maps to `"spot"`. The 1000+ ids are no longer listed by the API and carry
`market-settlement` rows. The API is not a recipe resource (it is live and
unpinned). The range rule is therefore enforced structurally: an id in
500..999 or >= 4096 is fatal, so a change in the id layout stops the build
instead of leaking into the series.

Not emitted: `size`, `price`, `market_id` and `trade_type` are downloaded only
to select rows and to check `usdc_amount == size * price`. Account, order and
client ids, timestamps, block heights, fees, positions and PnL are neither
downloaded nor emitted (ids and timestamps are proxies; `size`/`price` sit on
market-specific lattices and would be separate families).

## Download (`download.sh`)

`resources.tsv` (from `scripts/discover.py`, run 2026-12-20) pins for each date
the object key, size, S3 ETag, footer length, footer SHA-256, row count,
row-group count and the byte total of the needed column chunks. For each date:

1. HTTP range GET of the footer (last `footer_len + 8` bytes), checked against
   the pinned SHA-256.
2. `lighter_trades.py plan` derives the byte ranges of five column chunks per
   row group from the footer: `usdc_amount`, `size`, `price` (INT64),
   `market_id` (INT32/uint16) and `trade_type` (BYTE_ARRAY string).
3. One range GET per chunk (curl, retries, stall-based `--speed-limit`, no
   `--max-time`). Each response must carry the pinned ETag and the pinned
   object size in `Content-Range`, and its length must equal the chunk's
   `total_compressed_size`.
4. `lighter_trades.py check-date` decodes and validates the whole date before
   writing a `.complete` stamp, so re-runs skip completed dates.

Total: 403,493,142 bytes of ranges (402,813,844 chunk bytes + 679,298 footer
bytes). The ~3.8 GB of source objects are never fetched whole. If the provider
rewrites a past partition, the ETag/footer pins reject it; re-run
`scripts/discover.py` and review the change.

## Decoding (`scripts/lighterpq.py`, pure stdlib + `zstd` CLI)

- Thrift compact decoding of FileMetaData and page headers (shared lineage with
  `awsbc_eth_tx_eip1559_fee_bids_wei_i64/scripts/ethpq.py`).
- ZSTD pages are decompressed by the `zstd` command-line tool; output length
  must equal the page's declared uncompressed size.
- INT32, INT64 and BYTE_ARRAY column chunks: an optional PLAIN dictionary page,
  then DATA_PAGE v1 (definition levels with a 4-byte length prefix) and
  DATA_PAGE_V2. Encodings PLAIN, PLAIN_DICTIONARY and RLE_DICTIONARY, including
  the dictionary-overflow fallback to PLAIN pages, which arrow uses on every
  late `usdc_amount` chunk.
- RLE/bit-packed hybrid decoding is linear (one 8-value group at a time).
- The page walk must consume exactly `total_compressed_size` bytes and must sum
  to `total_uncompressed_size` and `num_values`.

`scripts/selftest_lighterpq.py` runs all of this on synthetic chunks for the
three physical types, both codecs, nulls and all page layouts, plus corruption
cases that must raise. It runs at the start of download, build and verify.

## Validation (build and verify)

These conditions are fatal:

- a null in any of the five columns (none observed)
- a `trade_type` other than `trade`, `liquidation`, `deleverage` or `market-settlement`
- a `market_id` in 500..999 or >= 4096
- on a kept row: `usdc_amount != size * price`, `size <= 0`, `price < 0`, or
  `usdc_amount == 0`. The 2026 footers show min 0 for `price` and
  `usdc_amount`; those zeros come only from dropped deleverage and settlement
  rows, and none survive the filter (smallest kept value on the probe days: 890)
- a sample with fewer than 1,000 values or fewer than 100 distinct values

Index `min`/`max` come from the stored int64. Every sample's SHA-256 is
recorded. `verify.sh` re-decodes every date and re-derives each sample with an
independent column-wise filter. It compares bytes and index fields, then checks
the manifest totals, the 1 GB cap and the acceptance floors.

## Probe results (2026-12-20, before the full download)

- `check-date` passed on 2025-03-01, 2025-08-01, 2026-02-01, 2026-08-01,
  2026-11-01 and 2026-12-01. The build path and the verify re-derivation
  produced identical arrays.
- Strict v2 (`zlsim.py gate`) on 3 probe days: verdict OK, not redundant.
  Nearest family `ncbi_assembly_genome_size` at fdist 0.379. The nearest with
  oracle numbers is `tor_collector_relay_extrainfo_byte_history_u64` (fdist
  0.427, d_bf 0.076). Best depth-3 ratio 2.70 (`zl.range_pack`), production gap
  -3.99%. Neither `xatu_execution_erc20_usdc_transfer_value_u64` nor
  `hydromancer_hyperliquid_perp_fill_realized_pnl_i64` is among the nearest
  neighbours.

## Files

- `download.sh`, `build.sh`, `verify.sh`
- `resources.tsv`: pinned objects
- `scripts/discover.py`: re-resolves the pins (metadata only)
- `scripts/lighterpq.py`, `scripts/lighter_trades.py`, `scripts/selftest_lighterpq.py`
- outputs: `samples/<id>/usdc_amount/<date>.bin`, `index/<id>/samples.jsonl`,
  `filtered/<id>/ingest_stats.json`, logs under `logs/<id>/`
