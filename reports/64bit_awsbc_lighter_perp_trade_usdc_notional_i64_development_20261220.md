# Lighter perpetual-futures trade notional int64 development

## Outcome

Accepted `awsbc_lighter_perp_trade_usdc_notional_i64`. It is the first Lighter material in the corpus. The single primary series is `usdc_amount`: the notional value of each Lighter perpetual-futures order-book fill, in 1e-6 USDC, as native Parquet INT64. There is one sample per pinned UTC day, in native file order.

The quantity is distinct from the accepted crypto material:
- `trade_ticks`: Binance aggtrade price and quantity, floats.
- `blockchain_tx_values`: ERC-20 USDC transfers and bitcoin outputs.
- `derivatives_fill_realized_pnl`: Hyperliquid realized PnL, signed and about 49% zero.

Strict v2 verdict is OK.

## Source and rights

- Source: `s3://aws-public-blockchain/v1.1/lighter/core/mainnet/trades/date=YYYY-MM-DD/trades.parquet`. Access is anonymous HTTPS in us-east-2 and the bucket is not requester-pays. There are 43 columns, written by parquet-cpp-arrow with ZSTD and 1M-row row groups.
- Pins (in `resources.tsv`, one row per date): object key, size, S3 ETag, footer length and SHA-256, row count, row-group count and column-chunk byte total.
- License: MIT-0.
  - The Registry of Open Data on AWS entry `aws-public-blockchain.yaml` (ManagedBy AWS) has one dataset-level field, `License: https://github.com/aws-samples/digital-assets-examples/blob/main/LICENSE`.
  - It lists `| Lighter Core | Lighter | s3://aws-public-blockchain/v1.1/lighter/core/ |`.
  - The linked file is MIT No Attribution text.
  - Registry YAML sha256 `4a5e6f7757c1901e409eb133d98964a027a8cb592e44ce62aa9d9a547bf16bf3`; LICENSE sha256 `ef47b4ae2a1a8d38ef87b38dc5927967e7b472ffa3f7d125e89dbc8353a1e7af`.
  - This is the same basis as the accepted `awsbc_eth_tx_eip1559_fee_bids_wei_i64` and `hyperliquid_btc_l2book_level_size_price_u32` (a provider-maintained v1.1 path).
- Caveat: the Lighter folder is maintained by the provider Lighter under the AWS-managed entry. The registry's single License field covers the whole entry and names the path.
- Privacy: only `usdc_amount`, `size`, `price`, `market_id` and `trade_type` are fetched. No account, order or client ids, hashes, fees or PnL.

## Shape and conversion

- Natural record: one UTC-day trades partition. The dates are the 1st of each month from 2025-02-01 to 2026-12-01, 23 in all; the first partition in the bucket is 2025-01-17.
- `download.sh` range-fetches, per date, the footer and then five column chunks per row group.
  - Total: 403,493,142 bytes, out of about 3.8 GB of objects.
  - Every response must carry the pinned ETag and object size, every footer must match its pinned SHA-256, and every chunk length must equal `total_compressed_size`.
- Decoder: `scripts/lighterpq.py`, pure stdlib plus the `zstd` CLI.
  - Handles Thrift compact, RLE/bit-packed hybrid, PLAIN dictionary, RLE_DICTIONARY and PLAIN fallback pages.
  - Each chunk must consume its bytes and `num_values` exactly, and any null is fatal.
  - A synthetic self-test runs at the start of download, build and verify.
- Selection:
  - Kept: internal `market_id` 0..999 (perps) with `trade_type` `trade` or `liquidation`.
  - Dropped: spot markets (2048..4095; 16k–401k rows/day since 2026-01), expiring outcome markets (1000..2047; 7,471 and 6,103 rows, on 2026-11-01 and 2026-12-01 only) and `deleverage` rows (0–16/day; their price is stored as 0). The 2,059 and 1,784 `market-settlement` rows on those two days are outcome-market rows and are dropped with them.
  - Fatal: an unknown `trade_type`, or a `market_id` in 500..999 or at 4096 and above.
  - Checked on every kept row: `usdc_amount == size * price` exactly, `size > 0`, and a non-zero notional.
- Unit: every Lighter market has `size_decimals + price_decimals = quote_decimals = 6`, so all perps share 1e-6 USDC.

## Accepted output

- Rows scanned: 46,489,761
- Primary samples: 23
- Primary values: 45,469,570
- Primary bytes: 363,756,560 (int64 little-endian)
- Minimum sample: 83,225 values (2025-02-01)
- Median sample: 1,599,251 values (2026-07-01)
- Maximum sample: 8,363,206 values (2025-12-01)
- Value range: 890 to 4,395,820,000,000 (about $0.0009 to $4.4M)
- Values above 2^32: 0.56% to 6.4% per day
- Perp markets per day: 20 (2025-02) to 205 (2026-12)
- Strict v2: OK.
  - Nearest family `ncbi_assembly_genome_size`, fdist 0.3815.
  - best_bf 2.44 (`zl.range_pack`), gap -4.66%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it exited 0, re-deriving all 23 samples from local chunks and matching their bytes, index min/max/sha256 and manifest totals.
- **Offline build:** build.sh, verify.sh and the decoders make no network calls (grep), and no script contains credentials.
- **Bytes:** I read 7 days with `array('q')`.
  - Every value is positive and the distribution is heavy-tailed.
  - The most common value covers at most 0.04% of a day.
  - Multiples of 1e6 are 0.1% or less.
  - Adjacent repeats come from taker sweeps across price levels, not duplication.
  - Bit lengths span 10 to 42, so 64 bits is the native width, not a widening.
  - Days with low distinct ratios (2025-11-01 and 2026-08-01) are not degenerate.
- **Homogeneity and id layout:**
  - The live `orderBooks` API shows all 235 perp and 11 spot markets with decimals summing to 6 and multiplier 1.0 for every perp.
  - Footer stats for 2026-12-01 show internal `market_id` at most 2058 against `public_market_index` up to 14139.
  - I range-fetched the 181,920-byte `public_market_index` chunk of rg2 and joined it to `market_id`. Internal ids <1000 map to API perps (184), 2048+ to spot (8), and 1000+ to delisted outcome markets (49). Every mapping is one-to-one and none mismatch.
- **Rights:** the live registry YAML and LICENSE are byte-identical to the pinned copies, and I confirmed the License field, the Lighter Core row and the MIT-0 text.
- **Novelty:**
  - `novelty.py --terms` found nothing outside the candidate's own rows.
  - `--url` crashes on another recipe's URL ('Invalid IPv6 URL'), so I grepped by hand: the bucket host appears only in the eth and hyperliquid recipes.
  - The type/instrument/archive check returned 0/0/0.
- **Documentation nits, not blocking:** the manifest `semantic_meaning` says "1-10% of values exceed 2^32" and "up to ~1.45e12". The realized figures are 0.56–6.4% and a maximum of 4.4e12.
