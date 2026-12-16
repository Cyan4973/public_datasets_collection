# ethPandaOps Xatu Canonical Execution Transactions (Ethereum Mainnet, Post-Merge, CC BY 4.0): Per-Transaction Receipt Gas Used in 1000-Block Partition Files, UInt32

- Candidate id: `xatu_execution_tx_gas_used_u32`
- Width: uint32
- Quantity: Gas charged by each transaction's receipt (gas_used, integer gas units: exactly 21000 for plain transfers, tens of thousands to millions for contract calls; the upstream column is UInt64 but values fit in u32).
- Source: https://github.com/ethpandaops/xatu-data/blob/master/schema/canonical_execution_.md
- Resources: https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_transaction/1000/23000000.parquet, https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_transaction/1000/20000000.parquet, https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_transaction/1000/24000000.parquet
- License: CC-BY-4.0
- License evidence: https://github.com/ethpandaops/xatu-data/blob/master/README.md#license
- License quote: This work is licensed under CC BY 4.0
- Natural record: One upstream Xatu partition file covering 1000 consecutive blocks (all transactions in block order). A single block (~150-300 tx) is below the 1000-value median floor, so the publisher's 1000-block file is the natural unit, as in the existing xatu recipes.
- Estimated samples: 120
- Estimated primary values: 24,000,000
- Estimated download bytes: 120,000,000
- Estimated primary bytes: 96,000,000
- Decode path: For each selected partition: curl a range GET of the footer (last 8 bytes, then the ~2.5 KB thrift FileMetaData), locate the gas_used column chunk in each row group, and range-GET only those bytes. Decode the Parquet ZSTD codec 6 pages with stdlib compression.zstd (Python 3.14). The thrift compact parser, codec handling and page decoding already exist in staging/xatu_execution_block_base_fee_per_gas_wei_u64 and datasets/xatu_mev_relay_builder_bid_value_wei_u64. Check every value is <= 2^32-1 and write little-endian u32 in row order.
- Novelty kind: new_quantity
- Measurement type: blockchain_transaction_gas_used
- Instrument line: Ethereum execution layer (canonical chain via Xatu ClickHouse export)
- Archive collection: ethPandaOps Xatu public Parquet exports
- Novelty evidence: novelty.py --url .../canonical_execution_transaction/ --terms gas_used canonical_execution_transaction: same host but different tables (canonical_beacon_validators, mev_relay_bid_trace, staging canonical_execution_block base_fee). No recipe, registry or ledger entry uses the canonical_execution_transaction table or per-tx gas_used. awsbc_eth_tx_eip1559_fee_bids_wei_i64 covers fee bids in wei (i64) from a different archive, not gas consumption. Byte regime: one exact-value spike (21000) holding a large share of rows, plus clustered contract-call values and a heavy tail to ~30M.
- Homogeneity: One quantity and unit (gas units charged by the receipt), from the post-Merge era only (block >= 15,537,394), to avoid pre-2017 and PoW-era regime shifts. Choose ~120 partitions evenly spaced from 15.6M to the latest complete chunk. Single series, with no gas_limit or gas_price interleaving. Note that after EIP-8037 the schema says receipt gas_used is not the sum of the state/execution dimensions, so cap the range before EIP-8037 activation if a regime change shows up.
- Risks: Outside the focus domains. The value distribution was not sampled (footer only), so the per-file tx count (~150-300k) is estimated. The Strict v2 gate may still match it to existing heavy-tailed u32 count families (azure blob bytes, LLM token counts). It is deterministic protocol accounting rather than a physical measurement, which a judge may weigh. The values should be checked to see that they really need more than 16 bits overall (contract calls are mostly 30k-300k, so they should).
- Probe evidence: One-byte range GETs returned 206 for chunks 20000000, 23000000 and 24000000 (Content-Length 27,464,354 / 30,967,612 / 28,567,512). Footer read of 23000000.parquet: footer 2,479 bytes, PAR1 magic, schema columns include block_number, transaction_index, gas_limit, gas_used, gas_price, transaction_type, max_fee_per_gas, written by ClickHouse v24.2.2.71. README license: CC BY 4.0. Schema doc: gas_used UInt64 'The transaction gas used, as the receipt charges it'.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_005806_694396.jsonl`).
