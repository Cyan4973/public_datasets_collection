# Xatu mempool gas_price uint64 development

## Outcome

Accepted `xatu_mempool_tx_gas_price_wei_u64`. It holds Ethereum mainnet public-mempool fee bids from the ethPandaOps Xatu `mempool_transaction` daily Parquet exports. Each sample is one UTC day of `gas_price` values, in wei per gas, for every pending-transaction observation made by the single Amsterdam (`ams3`) sentry, in stored event-time order.

The material is new content in a known modality (fee bids). The local corpus already holds on-chain EIP-1559 priority tips (`awsbc_eth_tx_eip1559_fee_bids_wei_i64`), the protocol base fee (`xatu_execution_block_base_fee_per_gas_wei_u64`) and builder payments (`xatu_mev_relay_builder_bid_value_wei_u64`). This recipe adds a different quantity: the total gas price or max-fee cap in mempool arrival order, including replacements and bids that were never included. Strict v2 measures it as distinct, verdict OK. The nearest family is `sec_fsd_2015q1_2024q4_numeric_values_i64` shares-authorized at fdist 0.318 and d_bf 0.615. The production gap is -8.93%.

## Source and rights

- Source: `https://data.ethpandaops.io/xatu/mainnet/databases/default/mempool_transaction/YYYY/M/D.parquet`, documented in `ethpandaops/xatu-data` `schema/mempool_.md`, where `gas_price` is `UInt128`, "The gas price of the transaction in wei", with mainnet coverage from 2023-03-03.
- Pinning: 49 days pinned in `dates.tsv` by content-length, multipart ETag, Last-Modified, footer length and SHA-256, rows, row groups and planned chunk bytes. The pinned objects were last re-exported on 2025-04-29 and 2024-08-07.
- Download: footer-driven HTTP range projection of only the `gas_price` and `meta_client_name` column chunks, 644,141,281 bytes in total. Whole files (84-520 MB each) are never fetched.
- License: CC BY 4.0. The xatu-data README says "This work is licensed under CC BY 4.0", and its License section says "Code: MIT / Data: CC BY". The public parquet files are presented as that dataset.
- Safety: addresses, hashes and the redacted IP/geo columns are never fetched. Sentry names are used only to select rows.

## Shape and conversion

- Natural record: one daily partition, restricted to the one sentry whose `meta_client_name` contains `ams3`. That name is pinned per day: `xatu-sentry-ams3-mainnet-mimicry-001` up to 2023-07-15, then `xatu-sentry-ams3-xatu-mimicry`. Any other count of `ams3` names is fatal.
- Decode: a pure-stdlib Thrift-compact parquet reader. ZSTD goes through Python 3.14 `compression.zstd`. It handles PLAIN dictionary pages, RLE_DICTIONARY data pages and PLAIN fallback pages, v1 and v2.
- Value conversion: `gas_price` is REQUIRED FLBA(16), a little-endian UInt128. Each value is `int.from_bytes(v, 'little')`, kept if below 2^64 and written as `<Q`. 303 values at or above 2^64 were dropped and counted, all on 2023-04-08 (0.039% of that day).
- Semantics: go-ethereum `tx.GasPrice()`, confirmed in the 2023 Xatu Go source (`pkg/mimicry/p2p/execution/event_transaction.go`: `GasPrice: event.GasPrice().String()`). For legacy and type-1 transactions this is the gas price; for type-2 it is the max-fee cap. The two cannot be separated across the window, because `type` is null before about 2023-09 and `gas_fee_cap`/`gas_tip_cap` are null. Both are the sender's upper bound per gas, in the same unit and scale.
- Not deduplicated: rows are observation events, and about 5% are re-sightings.
- Era: pre-Dencun only. Later fee caps are about 10x lower, a different scale regime.

## Accepted output

- File rows read: 304,396,449 (ams3 share 24.9%)
- Primary samples: 49 (1st, 8th, 15th and 22nd of each month, 2023-03-08..2024-03-08)
- Primary values: 75,731,208
- Primary bytes: 605,849,664
- Values per sample: minimum 432,320 (2023-03-22), median 1,689,116, maximum 2,928,685 (2024-02-22)
- Distinct values per day: 104,328-356,991
- Share of values at or above 2^32: 53.9-85.6% per day, 66.2% overall
- Exact gwei multiples: 38.0% overall
- Top-value share: 4.7-24.9% per day (worst: 12 gwei on 2023-04-01)
- Zeros: 468 overall
- Most common values overall: 1, 3, 10, 5 and 102 gwei

## Judge checks

- `gate.py staging/xatu_mempool_tx_gas_price_wei_u64`: PASS, no warnings.
- Reproducibility:
  - I ran `verify.sh` myself: exit 0, byte-exact re-derivation of all 49 days through an index-mask and `<QQ` path, with index fields, ingest stats and manifest totals matching.
  - `build.sh` and the Python scripts contain no network code.
  - `download.latest.log`: 49/49 days `chunk_validation=ok`.
- Bytes, inspected with `struct` on 2023-03-08, 2023-04-08, 2023-08-15, 2023-12-15 and 2024-03-08:
  - Ranges: daily medians 12-44 gwei, q99 265-400 gwei, top byte never used. These values need more than 32 bits, so u64 is the honest native width.
  - Row order: adjacent-equal rates are 0.206, 0.183 and 0.091, against shuffle expectations of 0.071, 0.031 and 0.009, and windowed quantiles drift smoothly (lag-1 autocorrelation 0.54-0.66). The event order is real and the dictionary-index decode is not scrambling rows.
  - Alignment: decoding 2023-04-15 row group 0 with the recipe's reader puts sfo3 in rows 0-3 and ams3 in rows 4-5, and rows 4-5 equal the sample's first two values (27,577,095,907 and 36,250,000,000).
- Rights: I opened the xatu-data README and `schema/mempool_.md` myself.
- Novelty:
  - No manifest in `datasets/` or `staging/` references `mempool_transaction`.
  - The registry, ledger and `novelty.py --terms/--type` show only the AWS tip family in the same modality.
  - The downstream 64-bit corpus has no mempool gas price; its `gas_feat` family is gas-sensor drift data.
  - `novelty.py --url` crashes on a malformed URL in the corpus. This is a tooling issue, so I did the URL check with grep.
- Strict v2 (from the driver): OK. No redundant series, sibling clones, fill warnings or interleave warnings.
- Homogeneity: one field, one observer, one fee regime. The 2023-07-22 sentry rename changes the row rate but not the value distribution.
- Minor notes, not blocking: the manifest's `archive_collection` is `data.ethpandaops.io/xatu`, while other Xatu recipes use `ethpandaops_xatu_public_parquet`. Size is 606 MB, over the roughly 100 MB downstream budget per family but under the 1 GB cap, with samples at natural day boundaries.
