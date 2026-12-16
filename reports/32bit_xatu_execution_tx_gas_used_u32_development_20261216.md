# Xatu Ethereum transaction gas used uint32 development

## Outcome

Accepted `xatu_execution_tx_gas_used_u32`: the receipt `gas_used` of every
Ethereum mainnet transaction in 130 evenly spaced 1000-block partitions after the Merge,
from the ethPandaOps Xatu public parquet export of
`default.canonical_execution_transaction`.

This family is distinct from the accepted Xatu and Ethereum recipes, which are all
64-bit and measure different quantities:

- `xatu_execution_block_base_fee_per_gas_wei_u64`: per-block base fee in wei
- `awsbc_eth_tx_eip1559_fee_bids_wei_i64`: per-transaction priority-fee bids in wei per gas
- `xatu_mev_relay_builder_bid_value_wei_u64`: builder bid values
- `xatu_beacon_validator_balances_gwei_u64`: validator balances

This recipe emits how much gas each transaction consumed, in integer gas units. The
stream is a heavy point mass at exactly 21000 (plain transfers), recurring
contract-call constants (41309, 46109 and 63209, the standard ERC-20
transfer and approve costs), and a heavy tail up to tens of millions.

## Source and rights

- Source: `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_transaction/1000/<C>.parquet`
  (ClickHouse v24.2, ZSTD, one row group, 23-77 MB per object), plus
  `canonical_execution_block/1000/<C>.parquet` (58-136 KB each, used only to check completeness)
- Pins: `partitions.tsv` holds the content-length and ETag of all 260 objects (the block files' ETag is a
  single-part MD5, checked against the downloaded body)
- License: CC BY 4.0. The xatu-data README states "This work is licensed under CC BY
  4.0" and "Data: CC BY", and marks the `canonical_execution_` tables as public
  parquet ("Public parquet files are available to everyone").
- Same host, publisher and license as four accepted recipes. Anonymous access, no
  credentials. Addresses, hashes and calldata are never fetched.

## Shape and conversion

- Each sample is one upstream 1000-block partition file: a contiguous slice of the chain
  in on-chain execution order.
- `download.sh` range-fetches only the footer and the `block_number`,
  `transaction_index` and `gas_used` column chunks: 90,466,788 bytes in total, against about 6.7 GB
  if the objects were fetched whole.
- A pure-stdlib parquet reader decodes the pages (Thrift compact, ZSTD via
  `compression.zstd`, dictionary/PLAIN, v1/v2). Its synthetic self-tests run in
  download, build and verify.
- Decoded min/max must equal the footer statistics of every column chunk.
- Rows are sorted by (block, transaction_index), and the index must be exactly 0..n-1
  in each block.
- For every block, the header `gas_used` from the block table must equal the sum of
  its receipts' `gas_used`. This is an end-to-end check against an independent upstream
  table. It also excludes post-EIP-8037 accounting.
- Values outside [21000, 2^32) abort the build; nothing is clipped or skipped.
- The upstream column is UInt64. It is narrowed losslessly to uint32, the narrowest standard width that holds
  the range.
- One discovery adjustment: target 23,285,000 moved to 23,296,000 to skip an upstream
  gap of empty or partial exports (2025-09). The rule is recorded in `discover.sh`.

## Accepted output

- Primary samples: 130 (10 in 2022, 31 in 2023, 31 in 2024, 31 in 2025, 27 in 2026)
- Block range: 15,538,000-26,400,999 (2022-09-15 to 2026-11-12)
- Primary values: 25,512,436
- Primary bytes: 102,049,744
- Sample size: minimum 114,999 values, median 168,906.5, maximum 490,466
- Empty blocks: 85 (at most 19 in one partition, right after the Merge)
- Distinct values: 801,282
- Top value 21000: 34.3% overall; 15.4%-69.4% per partition
- Values >= 2^16: 29.9%; values >= 2^24: 2,630; maximum 41,695,046
- After Fusaka, no partition maximum exceeds 2^24 = 16,777,216 (EIP-7825)
- Aggregate decoded SHA-256 (samples concatenated in index order):
  `2bf36b358391f59e33f0282b3b550df2d76996c36718a604c0a45e3a7803487a`
- Strict v2: OK
  - nearest family `azure_functions_blob2020_blob_bytes_u32`: fdist 0.305, d_bf 0.34, c_top3 0.40
  - best_bf 2.95, top operation `zl.tokenize_numeric_sorted`, gap -3.47%
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Mechanics.** `gate.py` passes with no warnings.
- **Reproducibility.**
  - I ran `verify.sh` myself: self-tests ok and `verify_summary=ok`. Every sample was rebuilt by
    direct placement at [block][transaction_index], with no sort, and matched on bytes,
    sha256 and index fields.
  - `build.sh` and `verify.sh` have no network calls.
  - The download log shows 130 `check ok` lines.
- **Bytes.** I decoded 9 samples across 2022-2026 with `struct`.
  - Every minimum is exactly 21000.
  - The quantiles, recurring ERC-20 gas constants and heavy tail are plausible receipt gas.
  - Maxima stop at or below 2^24 after Fusaka, as EIP-7825 requires.
  - All 130 sha256 values are distinct.
  - The uint32 is not hollow: 30% of values are >= 2^16, and values reach 26 bits.
- **Homogeneity.** One unit and one generation process (EVM receipt accounting),
  in the PoS era only. Gas-limit, EIP-7623 and EIP-7825 changes are parameter changes
  to the same quantity. The 69% share of 21000 in 2026 partitions reflects real waves of plain transfers,
  and it stays below the 80% fill threshold.
- **Rights.** I opened the xatu-data README and confirmed "Data: CC BY" and that the
  `canonical_execution_` parquet tables are public.
- **Novelty.**
  - `novelty.py --url/--terms`: no prior use of `canonical_execution_transaction`
    or per-transaction gas, locally or downstream.
  - `--type/--instrument/--archive`: 0 matches.
  - The vocabulary shows the other blockchain families are 64-bit fee, balance or amount series.
  - Labeled `new_quantity`.
- **Volume.** 102 MB from about 10,900 available post-Merge partitions, close to the
  ~100 MB per-family downstream target. Download-to-output ratio is about 0.9.
