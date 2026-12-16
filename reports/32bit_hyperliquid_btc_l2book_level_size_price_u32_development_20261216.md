# Hyperliquid BTC l2Book level size and price uint32 development

## Outcome

Accepted `hyperliquid_btc_l2book_level_size_price_u32`.

The recipe collects L2 order-book snapshots of the Hyperliquid BTC perpetual: 20 bid and 20 ask levels about every 0.55 s. It emits two native uint32 series:

- **Level size:** the resting size at each level, as an exact integer count of 1e-5 BTC lots.
- **Level price:** the price of each level in whole USD.

This is the first L2 price-ladder family in the corpus. The existing order-book material is Binance f64 top-of-book (`binance_usdm_futures_bookticker_2024_w01`) and f64 percent-band depth aggregates (`binance_usdm_futures_bookdepth_btc_eth_2024_w01`), both at 64 bits. The recipe also satisfies the retry condition of the blocked registry row `hyperliquid_l2book_sol_hourly`, which asked for an anonymous, non-requester-pays mirror of the Hyperliquid l2Book archive.

## Source and rights

- **Source:** `s3://aws-public-blockchain/v1.1/hyperliquid/mainnet/market_data/YYYYMMDD/H/l2Book/BTC.lz4`.
  - Region us-east-2, anonymous HTTPS, not requester-pays.
  - Objects were re-uploaded 2026-11-03.
  - One LZ4-frame JSON Lines object per UTC hour.
- **Pins:** 120 objects in `resources.tsv`, each pinned by key, size, ETag (single-part MD5) and S3 FULL_OBJECT SHA-256. Total 138,962,596 bytes (400,663–1,877,515 per object).
- **License:** MIT-0.
  - The Registry of Open Data on AWS entry `datasets/aws-public-blockchain.yaml` is `ManagedBy: Amazon Web Services`.
  - It sets the dataset-level field `License: https://github.com/aws-samples/digital-assets-examples/blob/main/LICENSE`, which is the MIT No Attribution text.
  - Its dataset table lists `| Hyperliquid | Hyperliquid | s3://aws-public-blockchain/v1.1/hyperliquid/ |`.
  - Registry YAML sha256 is `4a5e6f7757c1901e409eb133d98964a027a8cb592e44ce62aa9d9a547bf16bf3`; LICENSE sha256 is `ef47b4ae2a1a8d38ef87b38dc5927967e7b472ffa3f7d125e89dbc8353a1e7af`.
  - `download.sh` re-validates both files by content on every run.
- **Rights caveat:** the folder is maintained by Hyperliquid, a provider, under the AWS-managed entry.
  - The registry's single License field still covers the whole entry and names the path.
  - Hyperliquid's own historical-data documentation states no license and no reuse restriction.
  - This is the same basis as the accepted `awsbc_eth_tx_eip1559_fee_bids_wei_i64`, whose folder is AWS-maintained.
- **Safety:** the files hold aggregated public price levels only (px, sz, n). There are no addresses, order IDs or account data.

## Shape and conversion

**Natural record.** One natural record is one hourly BTC l2Book file. That is one sample per series, with 3,461–6,689 snapshots per file (median 6,540.5).

Each JSON line is one snapshot: `raw.data.levels = [[20 bids best->worst], [20 asks best->worst]]`, and each level is `{px, sz, n}`.

**Decoding.** `scripts/lz4frame.py` is a pure-stdlib LZ4 frame decoder that verifies the header, block and content xxHash32 checksums. Its output is byte-identical to `lz4 -d` on all 120 files.

| series | source field | conversion | range |
| --- | --- | --- | --- |
| `level_size_lots` | `raw.data.levels[side][i].sz` | `I.F` → `I*100000 + int(F.ljust(5,'0'))`; more than 5 decimals, zero, or above u32 is fatal | 1 – 95,951,674 |
| `level_price_usd` | `raw.data.levels[side][i].px` | must match `<int>.0`; the integer part is stored | 66,682 – 123,970 |

**Layout.** Both series use the native layout: per snapshot, bids[0..19] then asks[0..19]. Value k belongs to snapshot k//40, level k%40. The order count `n` is not emitted.

**Selection.**
- The window is 2025-01-01..2026-05-31 (516 days). Sample i targets day `start + floor(i*516/120)` at hour `(7i) mod 24`, with a forward fallback when an object is missing or smaller than 250 KB.
- Each hour of day is used 4–6 times, and each month contributes 6–8 files.
- 2023–24 and everything from 2026-06-15 on are excluded because the cadence changes there.

**Validation in download, build and verify** (any violation is fatal):
- channel `l2Book` and coin `BTC`;
- exactly 20+20 levels, strictly monotone sides, and an uncrossed book;
- n ≥ 1;
- timestamps inside the file hour ±120 s, with at most 20 reconnect inversions of ≤ 1 s each;
- 2,500–7,600 snapshots per file, with a median spacing of 450–700 ms;
- no snapshot whose 40 prices are all multiples of $10 (a coarsened ladder).

**Native irregularities kept as recorded:**
- 13 files contain feed outages longer than 60 s at normal cadence. The longest is 806 s, in 20251115_h14.
- There are 2 reconnect time inversions in total.
- 3,111 consecutive snapshots are identical to the one before.

## Accepted output

- Source files: 120; snapshots: 770,458.
- `level_size_lots`: 120 samples, 30,818,320 values, 123,273,280 bytes.
  - Values per sample: min 138,440, median 261,620, max 267,560.
  - 31.4–80.2% of values per file exceed 65,535.
- `level_price_usd`: 120 samples, 30,818,320 values, 123,273,280 bytes, same sample shapes.
- Total primary: 61,636,640 values and 246,546,560 bytes, all little-endian uint32.
- Strict v2: STRONG.
  - `level_size_lots`: best_bf 3.13 (top op `field_lz`), gap −4.09%, nearest fdist 0.346 (`meta_cachelib_tectonic_block_io_size_u32`, d_bf 0.11), mode share 0.137.
  - `level_price_usd`: best_bf 72.7 (top op `delta_int`), gap −0.09%, nearest fdist 0.403.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/hyperliquid_btc_l2book_level_size_price_u32` returned PASS with no warnings.
- **Verify:** I ran `bash staging/.../verify.sh` myself.
  - It exited 0 with `verify ok primary_values=61636640 primary_bytes=246546560`.
  - All 120 files show `lz4cli=match`.
  - Verify re-derives every value with `decimal.Decimal` and struct, separately from the build parser.
- **Local-only build:** build.sh calls only `scripts/l2book.py build` over the pinned local downloads, re-checking size and SHA-256. There is no network use. A grep of the scripts found no credentials.
- **Bytes**, inspected with struct on 5 samples spanning 2025-01..2026-05:
  - Sizes are heavy-tailed and use bytes 2–3. The modal values are 11–15-lot dust orders, with mode share at most 20.4%.
  - The ladders are strictly monotone with mostly $1 steps, and the spread is mostly $1.
  - The 95,951,674-lot maximum is a native 959.51674 BTC bid wall at $108,160 in 20250704_h13. It is still present as 958.78378 BTC in the next snapshot.
  - 20,000 random levels compared by string arithmetic against JSON decoded with the `lz4` CLI: 0 mismatches.
  - All 240 sample SHA-256 values are unique.
- **Rights:**
  - I re-fetched the live registry YAML and the LICENSE. Both are byte-identical to the pinned copies, and I confirmed the License field, the Hyperliquid row and the MIT-0 text.
  - Hyperliquid's historical-data docs page (fetched) gives no terms, only its own requester-pays bucket.
- **Novelty:**
  - `novelty.py --url/--terms` found no Hyperliquid or L2-ladder recipe locally or downstream. The only matches were the Binance f64 bookdepth/bookticker at 64 bits, plus the blocked `hyperliquid_l2book_sol_hourly` row.
  - I had to run it through a /tmp wrapper: the stock `--url` path crashes on a malformed `https://www.exomol.com${links[0]}` URL in another recipe. This is a tooling robustness issue worth fixing separately.
  - `--type order_book_quotes` lists only the two Binance 64-bit baselines.
- **Homogeneity:** per-file median spacing is 537–590 ms, there is one coin and one unit per series, and both the hour of day and the month are evenly distributed.
