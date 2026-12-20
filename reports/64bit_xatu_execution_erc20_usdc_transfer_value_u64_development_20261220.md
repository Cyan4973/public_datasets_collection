# Xatu ERC-20 USDC transfer amount uint64 development

## Outcome

Accepted `xatu_execution_erc20_usdc_transfer_value_u64` from the ethPandaOps Xatu public parquet export of `canonical_execution_erc20_transfers` (Ethereum mainnet).

This recipe is the first ERC-20 token-amount family in the corpus. Each sample holds the `value` of every Transfer event emitted by the Circle USDC contract (`0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48`) in one upstream 1000-block partition. Values are in USDC base units (1 = 1e-6 USDC), in on-chain `(block_number, log_index)` order.

It differs from the accepted Xatu recipes, which cover validator balances, withdrawals, base fee, gas used, MEV bids, structlog PC and libp2p latency. Those use different tables and quantities. It also differs from `bitcoin_block_output_amounts_i64`, which holds BTC satoshi outputs: this is a fiat-pegged 6-decimal lattice with whole-dollar clustering, repeated multi-hop swap legs and spam/dust waves.

Novelty kind: new content in a known modality (on-chain transfer amounts in base units). Strict v2 measured it as novel (OK).

## Source and rights

- Source: `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_erc20_transfers/1000/<C>.parquet`, documented in `xatu-data/schema/canonical_execution_.md`.
- Pins: 302 partitions in `partitions.tsv`, each with content-length, ETag and Last-Modified (discover.sh, 2026-12-20).
- License: CC BY 4.0. The xatu-data README header says "This work is licensed under CC BY 4.0", and its License section says "Code: MIT / Data: CC BY". Canonical Execution is listed with public parquet files available to everyone.
- Attribution: ethPandaOps, Xatu data.
- Safety: only amounts are emitted. From/to addresses and transaction hashes are never downloaded.

## Shape and conversion

- Natural record: one upstream 1000-block parquet partition (`xatu_1000_block_partition_file`), the same unit as the accepted `xatu_execution_tx_gas_used_u32`.
- Selection: targets every 50,000 blocks from 11,000,000 to 26,400,000 (309 targets).
  - 6 targets moved forward to the first complete export: 11,750,000→11,751,000; 12,850,000→12,851,000; 14,500,000→14,501,000; 20,800,000→20,833,000; 23,100,000→23,126,000; 23,650,000→23,668,000.
  - 7 targets were skipped (23,300,000-23,600,000) because the upstream exports in that range are empty.
- Download: footer-driven HTTP range projection of only the `updated_date_time`, `block_number`, `log_index`, `erc20` and `value` column chunks: 499,677,704 bytes, about 15% of the 3.3 GB of objects.
- Decoding: the pure-stdlib `xatu_pq.py`, byte-identical to the copy in the accepted withdrawal recipe.
  - Rows are de-duplicated on `(block_number, log_index)` with the newest `updated_date_time` winning. 0 duplicates occurred.
  - Rows are kept on an exact match of the USDC address string.
  - The UInt256 FLBA(32) little-endian value is narrowed to uint64; any nonzero high byte is fatal. None occurred.
  - Rows are sorted by `(block_number, log_index)` and written as `<Q`.
- Zero-amount transfers (address poisoning) are kept as real on-chain values.

## Accepted output

- Primary samples: 302 (0 partitions dropped)
- Primary values: 7,703,397
- Primary bytes: 61,627,176
- Values per sample: minimum 3,986 (partition 17,150,000), median 10,544.5, maximum 135,674
- Bytes per sample: 31,888 to 1,085,392
- Distinct values: 2,977,687
- Value range: maximum 780,000,000,000,000 (50 bits, $780M); per-partition maxima span 42 to 50 bits
- Share of values >= 2^32: 16.46%
- Whole-dollar share: 24.48%
- Zero share: 7.52% overall
  - Worst partitions: 22,300,000 at 64.3%; 22,350,000 at 52.6%; 16,600,000 at 38.3%
- Other spam modes:
  - $3 transfers make up 26-50% of the 2020 partitions 11,150,000-11,450,000.
  - Dust of 100 and 1000 units makes up 27-35% of partitions 25,200,000-25,550,000.
  - No sample reaches 80% for a single value.
- Upstream rows over all tokens: 64,550,068
- Aggregate SHA-256 of the sample bytes in index order: `6740763eb8cddc3073216a3b9af88f06d13b59ebf6bd5d647ceef35abe059b54`

Strict v2: verdict OK.

| Measure | Value |
|---|---|
| best_bf | 2.59 |
| top op | `zl.sparse_num` |
| gap_pct | -3.0 |
| nearest family | `tr_ood:crossref_created_ts_u64` |
| fdist to nearest | 0.3118 |
| d_bf to nearest | 9.2% |
| c_top3 to nearest | 9.6% |
| mode share | 8.6% |

There are no redundant series, no sibling clones, no fill warnings and no interleave warnings.

## Judge checks

- `gate.py staging/xatu_execution_erc20_usdc_transfer_value_u64`: PASS, no warnings.
- `bash verify.sh`, run by the judge: exit 0 in 60 s. `verify_summary=ok`, re-derived byte-exact on an independent code path. Manifest totals and ingest stats match.
- build.sh and verify.sh use only local files under `.data/downloads`. The download log shows the current download.sh fetched all 302 pinned partitions.
- Bytes: I decoded samples across 2020-2026 with `struct`.
  - All 302 index rows match their files on size, sha256, min, max and zero_count.
  - All sha256 values are unique.
  - Distributions look like real USDC flows: round-dollar modes, adjacent multi-hop repeats, 42-50 bit maxima.
- On-chain cross-check by the judge, using public `eth_getLogs` filtered to the USDC Transfer topic:
  - blocks 21,000,000-21,000,001: 15 logs (v24.2 export);
  - blocks 26,350,000-26,350,002: 296 logs (v25.3 export).

  Both matched the first sample values exactly, in order and value. This confirms little-endian decoding, completeness and ordering.
- Scope: I recomputed the target rule over 309 targets. The 302 realized partitions, 6 moves and 7 skips match `partitions.tsv`, `partitions_footer.tsv` and the manifest text.
- Rights: I fetched the xatu-data README and schema page myself; the CC BY 4.0 data grant covers the documented parquet objects. No credentials and no personal data.
- Novelty: novelty.py, run through a /tmp wrapper because the tool currently crashes on a bracketed URL elsewhere in the corpus, finds only Xatu host-prefix matches to other tables. No erc20, usdc or stablecoin family exists locally, in the registry or downstream. The only same measurement_type family is `bitcoin_block_output_amounts_i64`, which Strict v2 does not rank near.
- Minor documentation notes, not blocking:
  - The README states "Downloaded 499,842,935 bytes in 871 s", while the download log records `fetched_bytes=499,677,704` over 857 s.
  - The README discloses the zero-amount waves but not the $3 waves in 2020 or the 100/1000-unit dust waves in 2025.
