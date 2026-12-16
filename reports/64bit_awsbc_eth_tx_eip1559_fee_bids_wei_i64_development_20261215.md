# Ethereum EIP-1559 priority-fee bids int64 development

## Outcome

Accepted `awsbc_eth_tx_eip1559_fee_bids_wei_i64`. It is the per-transaction EIP-1559 priority-fee (tip) bid of Ethereum mainnet, from the AWS-maintained Public Blockchain Data bucket.

The nearest accepted family, `bitcoin_block_output_amounts_i64`, holds transferred satoshi amounts. This recipe holds a fee *bid* per unit of gas: a wallet/bot-chosen price signal on a heavy round-gwei lattice, with zero tips and a long tail. There is no Ethereum, gas-price or fee-market quantity at any width locally or downstream. Novelty kind: `new_quantity` (the blockchain modality already exists).

## Source and rights

- Source: `s3://aws-public-blockchain/v1.0/eth/transactions/date=YYYY-MM-DD/part-00000-<uuid>-c000.snappy.parquet` (us-east-2, anonymous HTTPS, not requester-pays), maintained by AWS
- Pins (`resources.tsv`): object key, size, S3 ETag, footer length, footer SHA-256, row count, row-group count and column-chunk byte total for each of 64 dates
- Downloaded: 499,163,881 bytes of HTTP ranges (497,984,056 column-chunk bytes + 1,179,825 footer bytes). The ~38 GB of source objects are never fetched whole
- License: MIT-0. The Registry of Open Data on AWS entry `datasets/aws-public-blockchain.yaml` sets `License: https://github.com/aws-samples/digital-assets-examples/blob/main/LICENSE` and lists `| Ethereum | AWS | s3://aws-public-blockchain/v1.0/eth/ |`. That LICENSE is the MIT No Attribution text. Registry YAML sha256 `4a5e6f7757c1901e409eb133d98964a027a8cb592e44ce62aa9d9a547bf16bf3`; LICENSE sha256 `ef47b4ae2a1a8d38ef87b38dc5927967e7b472ffa3f7d125e89dbc8353a1e7af`. `download.sh` re-validates both by content on every run.

Unlike the Kubric case, the license is declared by the dataset's own registry License field, which is the data-license field of the AWS ODR schema. The license is not inferred from a code repository. The values are public ledger facts. Only five INT64 columns are fetched (`block_number`, `transaction_index`, `transaction_type`, `max_fee_per_gas`, `max_priority_fee_per_gas`), so no addresses, hashes, calldata or transfer values are downloaded.

## Shape and conversion

- Natural record: one UTC-day partition, the source's own file boundary. Sample dates are the 1st of each month from 2021-09-01 (first full month after London) to 2026-12-01.
- Decoding: pure-stdlib Snappy, Thrift compact and Parquet INT64 pages (dictionary page, DATA_PAGE v1/v2, PLAIN/PLAIN_DICTIONARY/RLE_DICTIONARY). A synthetic self-test with corruption cases runs before download, build and verify. Each page walk must consume `total_compressed_size` exactly and sum to `total_uncompressed_size` and `num_values`.
- Order: the files are not in chain order. Row groups overlap on every date, and 8 dates are row-shuffled (371k-1.45M adjacent inversions). Rows are sorted to canonical on-chain order (`block_number`, `transaction_index`). Duplicate keys and non-contiguous per-block indices are fatal; none occurred.
- Selection and missing values: transaction types 2, 3 and 4 are kept. Types 0/1 carry 0 (not null) in this source and are dropped by type: 15,519,371 of 87,121,946 rows. The fields are null-checked; a negative fee, priority > max fee, or a non-zero legacy priority fee is fatal. None occurred.
- Output: native INT64 copied bit-exactly as little-endian int64. No value filtering or clipping. 662 values exceed 1e13 wei; each is ≤ its `max_fee_per_gas`.

## Accepted output

- Dates: 64 (all realized)
- Transactions scanned: 87,121,946
- Primary series: `max_priority_fee_per_gas` (int64 LE, `native_numeric`)
- Primary values: 71,602,575
- Primary bytes: 572,820,600
- Minimum sample: 630,147 values (2021-09-01)
- Median sample: 958,456 values
- Maximum sample: 2,645,249 values (2026-05-01)
- Value range: 0 to 480,495,219,585,434 wei (2024-04-01)
- Distinct values per sample: 24,889 to 211,675

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: I ran it myself; exit 0. It reports samples=64, values=71,602,575, bytes=572,820,600, median 958,456.
- Decoder independence: decoded per-chunk min, max and null_count matched the parquet-mr footer statistics on 95/95 column chunks (all five columns, every row group of 2021-09-01, 2023-01-01, 2025-08-01 and 2026-12-01).
- Bytes: I inspected 7 samples across the span with `array('q')`.
  - 2021-2023: round-gwei lattice (1.5 gwei mode at 32-43%, 74-87% multiples of 0.1 gwei).
  - 2024: 0.1-gwei tips dominate (39%).
  - 2026: wei-level bot tips dominate (2 wei at 12%).
  - Zero tips run 1-8%. Values above 2^32 are common in 2021 (q90 7.5e10) and form a ~1% tail later, so int64 is honest.
  - Within blocks, tips descend in on-chain order (builder ordering).
  - The 64 SHA-256 values are distinct. No degenerate or filler samples.
- Coverage: post-Merge block spans are 7,099-7,178 per day with 0-12 unseen blocks; pre-Merge spans show 92-233 unseen (empty PoW blocks). Type 3 appears from 2024-04 (Dencun) and type 4 from 2025-06 (Pectra). 2023-01-01 is small (742,785 rows) but spans 7,172 blocks, so it is not truncated.
- Rights: I re-fetched the live registry YAML and LICENSE; both are byte-identical to the pinned copies. No credentials appear in any script.
- Novelty: `novelty.py` URL, term, type, instrument and archive queries return no accepted, registry or downstream Ethereum or fee-bid family.
- Strict v2 (driver): STRONG. best_bf 10.08 (zl.field_lz), gap -6.48%. Nearest is `tr_ood:binance_spot_aggtrades_price_f64` at fdist 0.57, not a clone. No redundant series, sibling clones, fill warnings or interleave warnings.
- Residual risk (documented in README): from the transactions table alone, an empty block cannot be told apart from a missing one. Observed spans fit genuine empty blocks.
