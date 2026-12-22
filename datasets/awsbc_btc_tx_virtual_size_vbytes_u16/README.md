# awsbc_btc_tx_virtual_size_vbytes_u16

Per-transaction **virtual size** (`virtual_size`, vbytes = ceil(BIP141 weight / 4))
of every Bitcoin transaction, coinbase included, from the AWS Public Blockchain
Data daily partitions `s3://aws-public-blockchain/v1.0/btc/transactions/`.
One sample is one UTC-day partition: the `virtual_size` column in on-chain
(block_number, index) order, stored as little-endian `uint16`.

vbytes are the unit Bitcoin block space and fees are priced in (fee rate =
fee / vsize; block limit 1,000,000 vB). The values form a multimodal lattice set
by standard script templates (141, 110, 144, 142, 151, 154, 113, 153 vB peaks in
2025) with a long tail of consolidations, batch payouts and inscriptions.

## Source and license

- Registry of Open Data on AWS entry
  `awslabs/open-data-registry/datasets/aws-public-blockchain.yaml`:
  `| Bitcoin | AWS | s3://aws-public-blockchain/v1.0/btc/ |` (maintained by AWS),
  `License: https://github.com/aws-samples/digital-assets-examples/blob/main/LICENSE`.
- That LICENSE is MIT-0 (no attribution condition). Same evidence basis as the
  accepted `awsbc_eth_tx_eip1559_fee_bids_wei_i64` and
  `awsbc_lighter_perp_trade_usdc_notional_i64`. `download.sh` re-fetches both
  files and re-checks the statements on every run.
- Anonymous HTTPS on the public bucket (us-east-2, not requester-pays).

## Scope

- Dates: every third UTC day of calendar 2025 starting 2025-01-01
  (2025-01-01, 01-04, ..., 12-30): **122 samples**, a rule fixed before looking
  at values. 2025 avoids the April-July 2024 Runes surge (130 vB Runes
  transactions dominated) and pre-SegWit years where vsize == size.
- Pinned in `resources.tsv` (resolved 2026-12-22 by `scripts/discover.py`):
  object key, size, ETag, footer length + SHA-256, row count (264,912 ..
  643,239 per day; 51,378,729 total), row groups (4-6), column-chunk bytes.
  The 2025 objects were rewritten upstream on 2026-02-18, so a further rewrite
  is detected by the ETag/size/footer checks and rejected.
- Expected output: about 51.3 M values, about 102.7 MB.

## Download (byte ranges only)

Day files are 0.45-0.7 GB and are never fetched whole. Per date `download.sh`
fetches the footer (last `footer_len + 8` bytes, ~30 KB) and, per row group,
only three INT64 column chunks: `virtual_size`, plus `block_number` and `index`,
which are used only to prove that every block of the day is complete. Total:
207,200,093 bytes (203.5 MB chunks + 3.7 MB footers), asserted exactly at the
end of the run. Every range response must carry the pinned ETag and object size
(Content-Range); each date is fully decoded and validated (`btcvsize.py
check-date`) before it is marked complete.

## Decode and conversion

`scripts/btcpq.py` is the pure-stdlib Parquet reader of the accepted ETH recipe
(snappy, Thrift compact, RLE/bit-packed hybrid, PLAIN / dictionary INT64 pages,
DATA_PAGE v1 and v2, definition levels), with one change: `schema_leaves` walks
the nested Bitcoin schema (inputs/outputs/txinwitness list groups) and returns
only top-level primitive columns, and `column_chunks` also returns the footer
column statistics. `scripts/selftest_btcpq.py` exercises it on synthetic data
(including a Bitcoin-like nested footer where nested `index`/`value` leaves must
not shadow the top-level columns) before every download, build and verify.

Probed page layout (2025 files, parquet-mr 1.10.1): one PLAIN dictionary page +
one DATA_PAGE (v1) with PLAIN_DICTIONARY values per chunk; columns are optional
(max definition level 1); no nulls observed.

Conversion: chunks of all row groups concatenated in file order ->
block-completeness validation -> rows sorted by (block_number, index) ->
`virtual_size` values <= 65535 written as `<u2`, one file per date.

**Order decision: on-chain order for every day.** The upstream files come in two
layouts. 101 of the 122 are a full Spark row shuffle (about 50% adjacent
inversions; e.g. 2025-01-01 has 270,465 block runs for 291,805 rows, so in-block
adjacency is destroyed). The other 21 keep each block contiguous with 0
inversions inside it, but the blocks are permuted (<= 0.02% adjacent inversions,
e.g. 2025-11-30 with 81 of 517,534). A hash-shuffle order is an ETL artifact,
not a natural record order, so every day is re-sorted to on-chain
(block_number, index) order, the order transactions are serialized in blocks.
The accepted `awsbc_eth_tx_eip1559_fee_bids_wei_i64` from the same AWS v1.0 ETL
does the same. The sort key is unique because every block is proven complete,
so the result is deterministic. The per-day value multiset is unchanged by the
sort. The file-order inversion count stays in `ingest_stats.json`
(`file_order_adjacent_inversions`) as an informational diagnostic and is
re-checked by `verify.sh`.

## Validation and missing values

- Every page must decode and consume its chunk exactly; decoded per-chunk
  min / max / null_count must equal the footer column statistics.
- Every block of the day must hold exactly the indices 0..n-1 (no duplicates,
  no gaps) -> the day is complete.
- `virtual_size > 65535`: dropped and counted, never clipped (realized:
  22,586 of 51,378,729 rows = 0.044% overall, 12-504 per day; 408 of 292,213
  on 2025-01-01, largest 264,721 vB).
- Null `virtual_size`: dropped and counted; > 0.1% in a day is fatal.
  Null `block_number`/`index`, or `virtual_size < 60`, is fatal.
- Each sample: >= 1,000 values, >= 100 distinct values, >= 1% above 255.
- `verify.sh` re-decodes everything, re-checks completeness with a different
  method (direct placement into per-block index slots, each filled exactly
  once), re-checks the informational file-order inversion counts, derives the
  expected on-chain sequence from those slots (blocks ascending, indices
  0..n-1, independent of build's sort), packs it with `struct`, compares bytes,
  drop counts, index fields (stored-uint16 min/max, SHA-256) and manifest totals.

## Author-phase probe statistics (2025-01-01, full day)

291,805 kept values, 4,397 distinct, min 99, max 65,482; 17.0% above 255;
zlib -9 ratio 2.46 in on-chain order (emitted), 1.82 in the shuffled file order.
Strict v2 feature pre-check against the cached 16-bit library (read-only):
nearest fdist 0.348 (`nasa_pds_messenger_mag_edr_raw_counts_i16`), next 0.355
(Svalbard GPR radargram), 0.381 (ISD dewpoint); the modal-size families
`hf_cesnet_tls_year22_ppi_packet_payload_size_u16` at 1.04 and
`hf_cesnet_quicext25_ppi_inter_packet_time_ms_u16` at 0.83. These author-phase
figures were computed on the file order; on-chain order gave a nearest fdist of
0.47 in the same pre-check.

## Files

- `download.sh`, `build.sh`, `verify.sh`: script contract, logs under
  `$DATA_DIR/logs/awsbc_btc_tx_virtual_size_vbytes_u16/`.
- `resources.tsv`: per-date pins.
- `scripts/discover.py`: how `resources.tsv` was resolved (metadata only).
- `scripts/btcpq.py`, `scripts/selftest_btcpq.py`: Parquet reader + self-test.
- `scripts/btcvsize.py`: plan / check-date / build / verify.
