# solarchive_solana_tx_account_pre_balance_lamports_u64

Exact `uint64` SOL balances, in lamports (1e-9 SOL), of every account referenced
by every non-vote Solana mainnet-beta transaction, read just before the
transaction executed (`balance_changes[].before`, which is Solana
`meta.preBalances`). One sample is one complete UTC-day transaction partition.

- Source: [SolArchive.org Solana datasets](https://huggingface.co/datasets/solarchive/solarchive)
  on Hugging Face, `txs/<day>/*.parquet`, pinned commit
  `6588cad2832e62be03972ac80d69c6af11d631c8`. Upstream: Google BigQuery public
  dataset `crypto_solana_mainnet_us`.
- License: CC BY 4.0. The dataset card's front matter says `license: cc-by-4.0`,
  and its License section says "This dataset is licensed under CC BY 4.0 ...
  Attribution required: "Data from SolArchive.org"". **Attribution: Data from
  SolArchive.org.** `download.sh` re-checks the card on every run.
- Scope: 5 complete UTC days: 2020-10-07, 2020-10-15, 2020-10-17, 2020-10-18
  and 2020-10-19. This covers 9 part files, 94 row groups, about 11.7M
  transactions and about 117.5M values, or about 940 MB of output.

## Why these days, and why only 5

The archive has 477 day partitions. Its first two weeks (2020-10-07..20) are the
lowest-volume ones: 0.5-1.6 GB per day, 19-67M balance slots per day. Later
days are 3-16 GB (2021). `scripts/discover.py` sorts the 14 days of that window
by their `before` level-slot count and takes them smallest first while the
output (8 bytes per slot) stays within the 1,000,000,000-byte primary cap. The
next day, 2020-10-16 with 29.95M slots, would bring the total to 1.18 GB. **The
cap, not the source, limits the sample count to 5.** Whole days are the
natural boundary:

- Rows are hash-sharded across part files by the upstream export, not
  slot-sorted. One probe found 97,004 distinct slots among 132,299 rows.
- Part files and row groups are therefore arbitrary shards.
- Blocks cannot be rebuilt from one file, and an October 2020 block holds only
  about 180 values.

## Pipeline

1. `discover.sh` (documentation only; metadata only, about 2 MB) fetches the
   partition indexes, CDN ETags and Parquet footers of all 14 days. It writes
   `files.tsv` (per part file: size, sha256, CDN ETag, footer length and
   SHA-256, rows, row groups, slots, chunk bytes) and `chunks.tsv` (per row
   group: offset, length, num_values, num_rows and uncompressed size of the
   `balance_changes.list.element.before` column chunk).
2. `download.sh` does the following:
   - Fetches the dataset card and transaction schema, and validates the
     license statements.
   - For each day, fetches `txs/<day>/index.json`. It must list exactly the
     pinned part files, so each sample is a complete day.
   - Range-fetches each footer (SHA-256 pinned) and each pinned column chunk.
     Every response must carry the pinned ETag and object size and the exact
     length. That is 291 MB in total, about 9.5% of the 3.06 GB of part files.
   - Decodes and validates each day with `soltx.py check-day` before marking
     it complete.
   - A chunk (at most 3.4 MB) is the resume unit, and completed chunks are kept
     across runs.
3. `build.sh` runs the synthetic self-test, then `soltx.py build`.
4. `verify.sh` runs the self-test, then `soltx.py verify`. Verify re-decodes
   every chunk and re-derives each sample with an independent 128-bit
   conversion (`struct` `>qQ` word split instead of `int.from_bytes`). It then
   compares the bytes and the index fields (min, max, SHA-256, counts) and
   checks values + null/empty lists == footer slots. It also checks the
   manifest totals and the floors. Finally, it rejects degenerate samples:
   fewer than 1,000 distinct values, one value at 80% or more, or no value
   above 2^32.

## Decoding

`scripts/solpq.py` is a pure-stdlib Parquet reader. It handles:

- Thrift compact footers and page headers, with a schema walk that gives the
  leaf's max repetition level (1) and max definition level (4).
- Snappy.
- RLE/bit-packed hybrid levels.
- `DATA_PAGE` v1 and `DATA_PAGE_V2`.
- PLAIN FLBA values, and PLAIN dictionary pages with `PLAIN_DICTIONARY` /
  `RLE_DICTIONARY` pages.

Any other codec, encoding or page type is a hard error. The observed files use
only Snappy, PLAIN and one v1 page per chunk. `scripts/selftest_solpq.py`
round-trips synthetic nested chunks covering null lists, empty lists,
multi-element lists, dictionary pages, dictionary overflow, and v2 pages with
compressed and uncompressed bodies. It also covers negative cases.

Values are `DECIMAL(38,9)` in `FIXED_LEN_BYTE_ARRAY(16)`: big-endian two's
complement unscaled integers. The export stores lamports × 10^9, so the
conversion checks the following for each value:

- the value is non-negative;
- it is exactly divisible by 10^9;
- the quotient is below 2^64.

It then writes the quotient as little-endian `uint64`. Any violation is fatal.

## Missing values

- A transaction with a null (def 0) or empty (def 1) `balance_changes` list
  contributes nothing. The count is kept per sample in the index
  (`transactions_without_balance_changes`).
- A null element (def 2) or a null `before` (def 3) is fatal.

## Value regime (probe: 2020-10-19 part 1, 1.28M values)

- 124,592 distinct values, minimum 0, maximum 2.5e16; 18.5% are above 2^32.
- Top values: 2,039,280 (20.8%, rent-exempt SPL token account), 457,104,960
  (11.0%), 7,299,063,360 (7.9%), 23,357,760 (7.5%), 1 (6.3%, program and
  sysvar accounts) and 0 (3.7%).
- Each transaction lists 3-19 accounts, with recurring per-program account
  patterns.

## Notes and risks

- `after` is excluded: it covers the same accounts and differs only by fees and
  transfers, so it is a near-clone sibling.
- The top-level `txs/index.json` starts at 2020-10-10, but the partition
  indexes and files for 2020-10-07..09 exist at the pinned commit and are
  validated directly.
- The realized build has no null or empty `balance_changes` lists on any of
  the 5 days, so `total_size_bytes` (940,026,488) equals 8 x the footer slot
  count (117,503,311 values) and matches the manifest exactly. All 94 row
  groups use only PLAIN data pages v1, with no dictionary pages and no v2
  pages.
- Realized per-day stats from verify: 1.86M-2.94M distinct values per day.
  The top value is 2,039,280, at 14.9-20.8% of each day. Between 18.5% and
  22.1% of values are above 2^32. The maximum is 4.5e16 on 2020-10-07 and
  about 2.5e16 on the other days.
