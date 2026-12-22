# Bitcoin transaction virtual size uint16 development

## Outcome

Accepted `awsbc_btc_tx_virtual_size_vbytes_u16`: the per-transaction virtual size (vbytes) of Bitcoin transactions, taken from the AWS Public Blockchain Data daily partitions. One sample is one complete UTC-day partition, in on-chain (block_number, index) order, stored as native little-endian uint16.

This is the first Bitcoin transaction-size family in the corpus. The other recipes from the same AWS bucket use different chains and prefixes:

- `awsbc_eth_tx_eip1559_fee_bids_wei_i64`: Ethereum fee bids (`v1.0/eth`)
- `awsbc_lighter_perp_trade_usdc_notional_i64`: Lighter trade notionals (`v1.1/lighter`)
- `hyperliquid_btc_l2book_level_size_price_u32`: Hyperliquid order book

`bitcoin_block_output_amounts_i64` holds satoshi amounts, not sizes. vbytes are the unit in which Bitcoin block space and fees are priced. The values form a multimodal lattice set by script templates (110, 141, 144, 153, 154 vB…), with a long tail of consolidations, batch payouts and inscriptions.

## Source and rights

- Source: `s3://aws-public-blockchain/v1.0/btc/transactions/date=YYYY-MM-DD/part-00000-<uuid>-c000.snappy.parquet`. It is anonymous HTTPS in us-east-2, not requester-pays, written by parquet-mr 1.10.1 with Snappy compression and 4–6 row groups.
- Pins: 122 objects in `resources.tsv`. Each has its key, size, S3 ETag, footer length and SHA-256, row count, row-group count and column-chunk byte total. The 2025 objects were rewritten upstream on 2026-02-18, so any further rewrite is rejected by the ETag, size and footer checks.
- License: MIT-0. The Registry of Open Data on AWS entry `aws-public-blockchain.yaml` lists `| Bitcoin | AWS | s3://aws-public-blockchain/v1.0/btc/ |` (ManagedBy Amazon Web Services). Its `License:` field points to `aws-samples/digital-assets-examples/LICENSE`, which is MIT-0 text with no attribution condition. This is the same basis as the two accepted `awsbc_*` recipes. `download.sh` re-fetches and re-validates both files on every run.
- Safety: only the transaction size integer is emitted. No addresses, scripts, hashes or amounts are downloaded or emitted.

## Shape and conversion

Per date, `download.sh` range-fetches:

- the Parquet footer;
- three INT64 column chunks per row group: `virtual_size`, plus `block_number` and `index`, used only to prove that each day's blocks are complete and to define order.

That is 207,200,093 bytes in total (203.5 MB of chunks and 3.7 MB of footers), asserted exactly. The source objects total about 66 GB and are never fetched whole.

`scripts/btcpq.py` is the accepted ETH recipe's pure-stdlib Parquet reader (Snappy, Thrift compact, RLE/bit-packed, PLAIN and dictionary INT64), extended to skip the nested inputs/outputs/witness list columns. It is self-tested on synthetic data before every download, build and verify. Every decoded chunk must:

- consume its bytes exactly;
- match the footer's min, max and null_count statistics.

Every block of a day must hold exactly the indices 0..n−1.

101 of the 122 upstream files are a full Spark row shuffle, and 21 are block-contiguous with the blocks permuted. File order is therefore an ETL artifact, and every day is re-sorted to on-chain (block_number, index) order, as in the ETH sibling. The sort key is unique once completeness is proven.

`virtual_size` values above 65,535 are dropped and counted, never clipped. Null `virtual_size` would be dropped, and more than 0.1% nulls in one day is fatal. Values below 60 and null block or index fields are fatal.

## Accepted output

- Samples: 122 (every third UTC day of 2025, 2025-01-01 .. 2025-12-30)
- Rows scanned: 51,378,729
- Dropped above 65,535 vB: 22,586 (0.044%; 12–504 per day; largest 998,206 vB)
- Null `virtual_size`: 0
- Primary values: 51,356,143
- Primary bytes: 102,712,286
- Values per sample: min 264,675, median 423,259.5 (gate; verify's upper median is 423,304), max 643,172
- Values above 255 per sample: 7.1–26.5% (median 13.3%)
- Values above 1023 per sample: 0.9–5.0%
- Distinct values per sample: 3,698–5,090
- Blocks per day: 115–180, with 0 missing block numbers inside any day's range
- Strict v2: STRONG. The nearest family is `usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16` (fdist 0.423, d_bf 0.19, c_top3 0.26). best_bf is 2.98 (top op `zl.range_pack`) and the transformer gap is −4.51%. There are no redundant-series, sibling-clone, fill or interleave flags.

## Judge checks

- `python3 tools/autocollect/gate.py staging/awsbc_btc_tx_virtual_size_vbytes_u16`: PASS with no warnings.
- `bash staging/awsbc_btc_tx_virtual_size_vbytes_u16/verify.sh` re-run by the judge: exit 0, 122 days verified, totals equal to the manifest.
- `build.sh`, `btcvsize.py` and `btcpq.py` contain no network calls, and no credentials appear in any script.
- Byte inspection with stdlib `struct` of 5 samples spread across the year:
  - modes are template sizes, with 141 vB at 13–18%;
  - each day starts with a coinbase-sized value;
  - 2025-09-28 has a 140 vB wave at 50.7%, a natural regime below the 80% fill threshold;
  - all 122 SHA-256s are distinct.
- Independent order check: two days (2025-09-28 and 2025-06-03, the block-contiguous layouts with 84 and 67 file-order inversions) were decoded with the reader and sorted as `(block_number, index, vsize)` tuples by the judge. Both equal the stored samples byte for byte. Coinbase (index 0) vsizes are 164–1151 vB.
- Rights: the judge read the downloaded registry yaml and LICENSE (sha256 4a5e6f77… and ef47b4ae…). The License field covers the bucket, and `v1.0/btc` is maintained by AWS.
- Novelty:
  - `novelty.py --terms` found no vsize or `v1.0/btc` match, and `--type/--instrument/--archive` returned 0 matches.
  - `--url` crashes with "Invalid IPv6 URL" while parsing some existing recipe URL. This is a tool bug unrelated to this recipe; the term and prefix checks covered the gap.
  - Labelled `new_quantity`: the corpus has other blockchain transaction quantities (ETH gas_used u32, fee bids i64, BTC output amounts i64), but not vsize.
