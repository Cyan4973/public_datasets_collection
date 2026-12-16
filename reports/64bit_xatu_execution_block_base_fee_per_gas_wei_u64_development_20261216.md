# Xatu execution-block EIP-1559 base fee uint64 development

## Outcome

`xatu_execution_block_base_fee_per_gas_wei_u64` is accepted. Each sample is one UTC calendar month of canonical Ethereum mainnet blocks. A sample holds the protocol `base_fee_per_gas` (wei per gas) of every block in block order, as little-endian uint64.

The quantity is new to the corpus:
- `xatu_beacon_validator_balances_gwei_u64` holds consensus-layer validator balances.
- `xatu_mev_relay_builder_bid_value_wei_u64` holds builder auction bids.
- `awsbc_eth_tx_eip1559_fee_bids_wei_i64` holds user-signed per-transaction priority-fee bids from a different source file.

This recipe instead holds the per-block price that consensus computes and burns. It is a multiplicative integer walk with steps bounded at 1/8.

## Source and rights

- **Source:** ethPandaOps Xatu public parquet exports of table `default.canonical_execution_block`, in 1000-block chunks at `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_block/1000/<C>.parquet`.
- **Chunks:** 12965000 .. 18908000, 5,944 chunks in total. All were last modified on 2024-10-21. Total size is 377,117,291 B.
- **Integrity:** each chunk's ETag equals md5(body). Realized size and MD5 are recorded in `downloads/<id>/chunks.tsv`, and three chunks have spot pins.
- **License:** CC BY 4.0 for the data. The xatu-data README says "This work is licensed under CC BY 4.0", and its License section says "Data: CC BY". The schema page `schema/canonical_execution_.md` documents these exact objects. The host and license are the same as for the two accepted Xatu recipes.
- **Personal data:** the author (fee recipient) and extra_data columns are never decoded or emitted.

## Shape and conversion

- **Reader:** a pure-stdlib parquet reader copied from the accepted MEV recipe. It handles the Thrift compact footer, ZSTD via `compression.zstd`, and PLAIN dictionary and RLE_DICTIONARY pages. It was extended for OPTIONAL columns: definition levels are decoded, and any null, a footer `null_count > 0`, or a REPEATED column is fatal. Synthetic self-tests cover valid v1 and v2 OPTIONAL pages and 5 malformed cases that must be rejected.
- **Field:** only `base_fee_per_gas` is emitted. `block_number` and `block_date_time` are used only for contiguity checks and month assignment.
- **Window:** from the London fork block 12,965,000 (2021-08-05 12:33:42 UTC, base fee exactly 1 gwei) to block 18,908,894 (2023-12-31 23:59:59 UTC). Months are pinned in `months.tsv`, and the 105 blocks from 2024 at the end of the last chunk are discarded and counted. The window excludes the lower-fee 2024+ regime, where values are often below 2^32 and gas limits were later raised. It therefore stays one scale band with a constant ~30M gas limit.
- **Step bound:** every check uses `8*|step| <= prev + prev//10,000,000`. The slack covers the protocol case of an odd parent gas limit with a completely full block, which happens on 4 real blocks. The largest realized relative step is 0.12500000835.

## Accepted output

- Samples: 29 (2021-08 .. 2023-12; 2021-08 starts partway through the month, at London)
- Primary values: 5,943,895
- Primary bytes: 47,551,160
- Sample size: minimum 171,427 values (2021-08), median 200,595, maximum 222,058 (2023-01)
- Value range: 1,000,000,000 .. 8,629,051,173,688 wei (block 14,688,911, 2022-05-01)
- Values below 2^32: 58,002 (0.98%), mostly 2022-07..2022-10 plus 2021-08 start and 5 in 2023-10
- Strict v2: OK. Nearest family is `internetarchive_advancedsearch:ia_item_size_bytes` (fdist 0.1816). best_bf 1.913 (`zl.field_lz`), gap_pct -0.05. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>` passes with no warnings.
- I ran `bash staging/<id>/verify.sh` myself and it succeeds:
  - self-tests pass;
  - the month regrouping from each block's own timestamp equals `months.tsv`;
  - per-chunk min/max equal the footer statistics;
  - sha256, index fields and manifest totals match.
- build.sh and verify.sh do no network I/O. `download.latest.log` shows the current script finished with all 5,944 chunks. The first run rejected only the 4 slack chunks, and they were accepted after the documented fix.
- **Bytes**, read with `struct` from all 29 samples:
  - 0 equal consecutive values in every month, and distinct counts of about n;
  - the largest step is ±0.125 in every month, and values run from 30 to 43 bits;
  - monthly medians match known fee history: 2021-11 at 119 gwei, 2022-09 at 8.9 gwei, 2023-05 at 51 gwei.
- **RPC cross-check:** I checked these against ethereum-rpc.publicnode.com.
  - Blocks 14688911, 17000000, 18908894 and 15537394 match exactly.
  - For the slack cases 13759485→13759486 and 14760021→14760022, gasUsed equals an odd gasLimit (29,999,829 and 29,970,705). The next base fee equals the exact integer EIP-1559 formula, and the recipe bytes match.
- **License:** I fetched the xatu-data README and the schema page myself.
- **Novelty:**
  - `novelty.py --url/--terms` matches only same-host recipes on different tables, plus the awsbc fee-bid recipe, which uses a different source file and field.
  - `--type/--instrument/--archive` returns 0 members.
- **Minor, no action needed:**
  - The builder's summary misstates the smallest month as about 196k blocks and the download as 378,053,009 B. The recipe files themselves are correct: 171k-223k blocks, about 370 MB, and `chunks.tsv` records 377,117,291 B.
  - The README's "33-42 bits" understates the 43-bit peak.
