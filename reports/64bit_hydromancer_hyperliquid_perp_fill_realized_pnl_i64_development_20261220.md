# Hyperliquid perp fill realized PnL int64 development

## Outcome

Accepted `hydromancer_hyperliquid_perp_fill_realized_pnl_i64`. It collects the per-fill realized profit or loss (Hyperliquid `closedPnl`, in USDC) of every perpetual-futures fill on Hyperliquid's own main venue. Sampling is one UTC venue-day file per sample, for 20 evenly spaced days of the Hydromancer Reservoir Hugging Face snapshot.

This family is new as a quantity. The only other Hyperliquid recipe, `hyperliquid_btc_l2book_level_size_price_u32`, holds 32-bit BTC order-book level sizes and prices from the AWS Public Blockchain archive. This recipe is per-fill signed money: zero-inflated, heavy-tailed, on a fixed-point lattice. Novelty kind: `new_quantity`. Strict v2 verdict: STRONG (nearest `pglib_opf_matpower_cases_numeric`, fdist 0.9116).

## Source and rights

- Source: Hugging Face dataset `Hydromancer/hyperliquid-reservoir`, pinned revision `62c3c9408a9bcac3de26227aa2d14018480ea4d8`, folder `fills_perp/hyperliquid/` (392 daily files, 130.6 GB).
- Pinned files: 20 days in `resources.tsv`, each with object size, xet hash (checked as the ETag of every 206 response), LFS SHA-256, footer length and SHA-256, num_rows, row-group count, and realized_pnl chunk byte total.
- Bytes fetched: 391,892,390 (391,453,333 column-chunk bytes plus 439,057 footer bytes) out of 6.29 GB of source files. Source files are never fetched whole.
- License: CC BY 4.0. The dataset card README at the pinned revision (SHA-256 `cc12d8bbfee18f61e7dbb2cf662f1bc3b06b300a8abc859c0e673a98cb517df9`) declares `license: cc-by-4.0`. Its "Licence and citation" section states: "This data is licensed under CC BY 4.0. You can use, share and build on it, including for commercial work, as long as you credit Hydromancer and link to https://hydromancer.xyz." The credit and link are carried in the recipe README and the manifest citation.
- Privacy: only the PnL number is emitted. Addresses, transaction hashes and order ids are neither downloaded nor emitted.

## Shape and conversion

- Natural record: one venue-day file `fills_perp_hyperliquid_<date>.parquet`.
- Days: index `round(k*391/19)` over the 392 days, from 2025-11-18 to 2026-12-14, roughly every 20.6 days.
- Row scope: every row is kept, in file order with row groups in file order.
  - Each trade appears twice, once per account.
  - The two rows of a trade are adjacent and hold independent account-level PnLs.
- Source field: `realized_pnl`, a Parquet `FIXED_LEN_BYTE_ARRAY(9)` `DECIMAL(precision 20, scale 10)` `REQUIRED` column. The schema is asserted in both the converted and the logical type on every footer.
- Conversion:
  - Each big-endian two's-complement unscaled integer (USDC × 1e10) is written bit-exactly as little-endian int64.
  - There is no rescaling and no float conversion.
  - A value outside int64 is fatal.
- Decoder: pure-stdlib Snappy, Thrift compact and PLAIN FLBA (`scripts/hlpq.py`).
  - All 4,984 pages are PLAIN data pages v1 (parquet-rs 57.0.0).
  - The page walk must consume exactly `total_compressed_size` and reproduce `total_uncompressed_size` and `num_values`.
  - The decoded count must equal the footer `num_rows`.
  - The dictionary and v2 paths are defensive and covered by a synthetic self-test.
- Scope exclusions: HIP-3 venues and the sibling columns (`fee`, `start_position`, `price`, `size`) are excluded.

## Accepted output

- Primary series: `realized_pnl` (int64 LE, `native_numeric`)
- Samples: 20
- Primary values: 100,463,328
- Primary bytes: 803,706,624
- Sample sizes: 2,272,786 values (2026-03-21) to 10,676,914 values (2026-09-23); median 4,731,516
- Zero share per day: 0.4757 to 0.5203
- Negative share of nonzero values per day: 0.450 to 0.512
- Nonzero values on the 1e4 lattice (the USDC 1e-6 granularity): 99.994% to 99.9996% per day
- Nonzero |v| > 2^31: 54% to 74% per day
- Extremes: -25,823,763,237,280,003 (2026-01-19, about -2.58M USDC) to 8,678,660,490,500,001 (2026-09-23, about +868k USDC)

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings.
- `bash staging/<id>/verify.sh`, run by the judge:
  - Exit 0, all 20 days verified.
  - It re-decodes every chunk with an independent unsigned big-endian conversion plus a two's-complement correction.
  - It matches sample bytes, the index (stored-int64 min/max, SHA-256), the ingest stats and the manifest totals.
- Local-only build: `build.sh` and `verify.sh` use only local `.data` files. No credentials appear in any script.
- Download log: `license_validation=ok`, `tree_pins_ok=20`, 391,892,390 range bytes.
- Footer statistics: across 4 days (28 row groups), every decoded per-row-group min/max equals the min/max that parquet-rs wrote into the footer `Statistics`, with null_count 0. This confirms the decode independently of the recipe's own code.
- Byte inspection with stdlib `array('q')` on 2025-11-18, 2026-03-21, 2026-09-23 and 2026-12-14:
  - Magnitudes peak at 1e9 to 1e10 (0.1 to 1 USDC) with a heavy tail.
  - Off-lattice values (about 3 to 5e-5 of nonzeros) are all ±1 unscaled unit, consistent with publisher-side float round-off and faithful to the stored DECIMAL.
  - Paired rows are rarely equal or mirrored.
- Interleave advisory (lag 2, ratio 0.106):
  - The judge range-fetched the 112 KB `crossed` column chunk of row group 0 of 2026-03-21.
  - Every row pair (2k, 2k+1) holds one taker and one maker row (524,288 of 524,288), and the order within the pair varies.
  - The zero indicator has autocorrelation of about 0 at lag 1 and 0.25 to 0.41 at lag 2.
  - Conclusion: this is natural trade-pair ordering of one homogeneous field, not a multi-component interleave. No repair is needed.
- Homogeneity: the judge range-fetched dictionary pages (1 to 2 KB each) for the first and last row groups of 2025-11-18 and 2026-09-23. Each holds a single value: `dex` = hyperliquid, `asset_class` = perp, `quote_symbol` = USDC, `fee_token` = USDC.
- Rights: the judge read the pinned README downloaded by the recipe. The SHA-256 matches the pin, and the CC BY 4.0 statements are present and cover the dataset including `fills_perp`.
- Novelty:
  - The repo `novelty.py` crashes on an unrelated bracketed URL, so the judge ran a patched copy in `/tmp`.
  - `--url` and `--terms` find no other recipe from the Hydromancer source. The only Hyperliquid family is the 32-bit l2book recipe, a different quantity and archive.
  - `--type derivatives_fill_realized_pnl`, `--instrument` and `--archive` return 0 matches. The vocabulary has no realized-PnL type.
- Strict v2 (driver): STRONG; no redundant series, no sibling clones, no fill warnings.
- Volume: the 1 GB cap is what limits the sample count. About 24 average days would fit out of 392, so 20 day samples spread over 13 months is appropriate. The download is lean column projection.
