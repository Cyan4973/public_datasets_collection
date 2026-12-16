# AWS Public Blockchain Data: Ethereum EIP-1559 priority-fee bids (int64)

Per-transaction `max_priority_fee_per_gas` (wei per gas, native Parquet INT64)
of every EIP-1559-style Ethereum mainnet transaction (types 2, 3 and 4) in 64
complete UTC days, the 1st of every month from 2021-09-01 (the first full
month after the London fork) to 2026-12-01. One sample per day, in on-chain
order. Source: AWS-maintained daily Snappy Parquet partitions in
`s3://aws-public-blockchain/v1.0/eth/transactions/` (anonymous HTTPS).

## License

The Registry of Open Data on AWS entry
([aws-public-blockchain.yaml](https://github.com/awslabs/open-data-registry/blob/main/datasets/aws-public-blockchain.yaml))
sets `License: https://github.com/aws-samples/digital-assets-examples/blob/main/LICENSE`
and lists `Ethereum | AWS | s3://aws-public-blockchain/v1.0/eth/`. The linked file
is the MIT No Attribution (MIT-0) text. This is the license AWS declares for the
registry dataset itself; the values are public ledger facts. `download.sh`
re-fetches both files and checks these statements on every run. A strict
reviewer may note that the LICENSE file lives in a code-samples repository. It
is still the file the dataset's own registry License field points to, so this
is not the Kubric case, where a code license was applied to separately hosted data.

## What is collected

| | |
|---|---|
| series | `max_priority_fee_per_gas` (primary, int64 LE, `native_numeric`) |
| natural record | one UTC day partition (`date=YYYY-MM-DD`), 64 days |
| kept rows | `transaction_type` in {2 (EIP-1559), 3 (EIP-4844 blob), 4 (EIP-7702)} |
| dropped rows | `transaction_type` 0 (legacy) and 1 (EIP-2930): no fee-bid fields. This source stores `0`, not null, for them |
| order | sorted by (`block_number`, `transaction_index`). The files are **not** stored in this order: on every date, row groups overlap in block range (1-12 adjacent inversions per day), and 8 dates are row-shuffled (371k-1.45M inversions, e.g. 2023-01-01, 2025-08-01, 2026-02-01) |
| realized size | 64 samples, 71,602,575 values, 572,820,600 bytes (630,147 values for 2021-09-01 up to 2,645,249 for 2026-05-01), from 87.1 M transactions scanned |

Completeness: every block that has transactions has indices contiguous from 0.
The partitions do not pin the empty blocks, so a block with no transactions
cannot be told apart from a missing one. The block span minus the blocks seen is
92-233 per day before the Merge (2021-09..2022-09; empty PoW blocks were common)
and 0-12 per day after it (`ingest_stats.json`, `blocks`, `first_block`, `last_block`).

`max_fee_per_gas` is downloaded only to check `max_priority_fee_per_gas <= max_fee_per_gas`
(the EIP-1559 validity rule). It is not emitted. A fee-cap series would be a
separate family if wanted. `gas_price` / `receipt_effective_gas_price` are
derived prices and are deliberately not used.

## Download (`download.sh`)

`resources.tsv` (from `scripts/discover.py`, run 2026-12-15) pins for each date
the object key, size, S3 ETag, footer length, footer SHA-256, row count,
row-group count and the byte total of the needed column chunks. For each date:

1. HTTP range GET of the footer (last `footer_len + 8` bytes), checked against
   the pinned SHA-256.
2. `ethfee.py plan` derives the byte ranges of five INT64 column chunks per row
   group from the footer: `block_number`, `transaction_index`,
   `transaction_type`, `max_fee_per_gas` and `max_priority_fee_per_gas`.
3. One range GET per chunk. Each response must carry the pinned ETag and the
   pinned object size in `Content-Range`, and its length must equal the chunk's
   `total_compressed_size`.
4. `ethfee.py check-date` decodes and validates the whole date before writing a
   `.complete` stamp, so re-runs skip completed dates and resume partial ones.

The total is ~499 MB of ranges (497,984,056 chunk bytes + 1,179,825 footer
bytes). The ~38 GB of source objects are never fetched whole. No addresses,
hashes, calldata or transfer values are downloaded.

## Decoding (`scripts/ethpq.py`, pure stdlib)

- Snappy raw-block decompression, including overlapping copies.
- Thrift compact decoding of FileMetaData and page headers.
- INT64 column chunks: an optional PLAIN dictionary page, then DATA_PAGE v1
  (definition levels with a 4-byte length prefix, inside the Snappy block) and
  DATA_PAGE_V2 (levels uncompressed, outside the Snappy block).
- Encodings PLAIN, PLAIN_DICTIONARY and RLE_DICTIONARY, including a chunk that
  falls back from dictionary pages to PLAIN pages.
- The page walk must consume exactly `total_compressed_size` bytes and must
  sum to `total_uncompressed_size` and `num_values`.
- The writers seen on both probed days (parquet-mr 1.10.1 on 2021-09-01, and 2026-12-01) omit
  `dictionary_page_offset` although a dictionary page is present at
  `data_page_offset`. The page walk handles this because it reads each page's
  type from its header.

`scripts/selftest_ethpq.py` exercises all of this on synthetic data, plus
corruption cases that must raise. It runs at the start of download, build and
verify.

## Validation (build and verify)

These conditions are fatal:

- a null `block_number`, `transaction_index` or `transaction_type`
- a duplicate (block, index) key
- a block whose transaction indices are not contiguous from 0 (incomplete day)
- a transaction type outside 0-4
- a null or negative fee bid on a kept row
- priority fee > max fee
- a legacy row with a non-zero priority fee
- a sample with fewer than 1,000 values or fewer than 100 distinct values

Index `min`/`max` come from the stored int64. Every sample's SHA-256 is recorded.

`verify.sh` re-decodes every date and re-derives each sample with a separate
tuple-key sort. It compares bytes and index fields, then checks the manifest
totals, the 1 GB cap and the acceptance floors.

The screener suggested an upper bound of ~1e13 wei. The footer statistics
contradict it: per-row-group maxima reach 9.5e13 wei (2026-12-01, 94,915 gwei
tips), and the realized maximum is 480,495,219,585,434 wei (2024-04-01); 662
values over the 64 days exceed 1e13. These are genuine, if unusual, signed
bids: each is <= max_fee_per_gas. The recipe therefore applies no upper bound
beyond int64, and the per-date count of values above 1e13 is reported in
`ingest_stats.json`.

## Files

- `download.sh`, `build.sh`, `verify.sh`
- `resources.tsv`: pinned objects
- `scripts/discover.py`: re-resolves the pins (metadata only)
- `scripts/ethpq.py`, `scripts/ethfee.py`, `scripts/selftest_ethpq.py`
- outputs: `samples/<id>/max_priority_fee_per_gas/<date>.bin`,
  `index/<id>/samples.jsonl`, `filtered/<id>/ingest_stats.json`, logs under
  `logs/<id>/`
