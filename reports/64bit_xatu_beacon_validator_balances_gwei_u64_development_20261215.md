# Xatu beacon-chain validator balance uint64 development

## Outcome

Accepted `xatu_beacon_validator_balances_gwei_u64`, built from the ethPandaOps Xatu public parquet exports of Ethereum mainnet consensus-layer state.

This is the first consensus-layer state family in the corpus. The nearest accepted blockchain families are `bitcoin_block_output_amounts_i64` (UTXO output amounts) and `awsbc_eth_tx_eip1559_fee_bids_wei_i64` (execution-layer fee bids). Both are heavy-tailed transaction amounts. This recipe instead keeps the beacon state's validator balance vector in validator-index order. The vector is tightly clustered near 32 ETH, and most of its information is in the low bits. Novelty kind is `new_source`. It is not a new modality, because 64-bit blockchain monetary amounts already exist.

## Source and rights

- Source: `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_validators/YYYY/M/D/H.parquet`. These are hourly ClickHouse parquet exports (ZSTD, dictionary and PLAIN pages, data page v1).
- Files: 72 hourly exports, one per month, pinned in `months.tsv` by size, ETag, Last-Modified, the sha256 of the exact footer, the target epoch, the row groups and the chunk bytes. Each month uses `YYYY/M/1/0`, except 2025-03, which uses `2025/3/2/0` because every 2025-03-01 export has 0 rows.
- Bytes fetched: 735,441,867 on disk, out of about 7.6 GB of whole files. Only the footers and the `epoch`, `index` and `balance` column chunks of the target row groups are fetched. The `meta_client_*` and geo columns are never requested.
- License: CC BY 4.0. The ethpandaops/xatu-data README says "This work is licensed under CC BY 4.0", lists "Code: MIT, Data: CC BY" with the 4.0 deed link, and says "Public parquet files are available to everyone". `schema/canonical_beacon_.md` documents `canonical_beacon_validators` and the exact URL pattern.

## Shape and conversion

Each natural record is the complete validator registry at one epoch: the smallest epoch in the month's first non-empty hour-00 export. The row groups are chosen from the footer epoch statistics, and the rows are filtered to `epoch == target`. Validator indices must be unique and exactly `0..N-1`. Balances are copied bit-exactly as parquet INT64 (UINT_64) values and written `<u8` in validator-index order, which is the order of the beacon state's `balances` list.

Missing values: exited and withdrawn validators appear as NULL up to 2026-06 (from 2023-05, after Capella) and as explicit 0 from 2026-07. No month mixes the two, and one rule drops both: 23,991,330 NULL rows and 8,992,739 zero rows in total. `effective_balance`, `status`, the epoch fields and collector metadata are not emitted.

Decoding uses a pure-stdlib parquet reader (`xpq.py`, derived from the accepted `minipq.py`). ZSTD goes through Python 3.14 `compression.zstd`. The pages seen were 378 dictionary pages, 410 v1 dictionary-encoded pages and 929 v1 PLAIN pages.

## Accepted output

- Samples: 72 (2021-01 .. 2026-12, one epoch per month)
- Primary values: 50,871,493
- Primary bytes: 406,971,944
- Registry size per sample: 67,304 (2021-01) .. 2,416,298 (2026-12)
- Kept values per sample: 67,304 (minimum) .. 1,102,228 (2025-08 peak); 771,246 in 2026-12
- Median sample (gate): 862,337 values
- Distinct values per sample: 48,244 .. 1,014,211
- Largest single-value share: 28.2% (2021-01, pending validators at exactly 32e9); under 1% in most months after 2023
- Medians: 32.2-33.9e9 gwei before Capella, about 32.006-32.010e9 after
- Maximum: about 2.049e12 gwei from 2025-06 (compounding validators); single outliers of 20.8e12 (2025-12), 71.8e12 (2026-03) and 15.4e12 (2026-05)
- Aggregate SHA-256 of the sample SHA-256s: `991f98788312e5d7e2cefdeb3149d2f1f19b1ef50b3d7dd381c87f6e9746692d`
- Strict v2: OK. Nearest family `tr_ood:metadata_epoch_u64`: fdist 0.328, d_bf 0.58, c_top3 0.65. best_bf 3.43 (`zl.field_lz`), gap_pct -6.98

## Judge checks

- `gate.py` passed with no warnings. I ran `verify.sh` myself: exit 0 in 2m14s. The synthetic self-test passed, and all 72 samples are byte-identical to the independent per-row re-derivation. The index, stats and manifest totals are consistent.
- `build.sh` reads only local footers and chunks; it makes no network calls. A grep finds no credentials or auth headers in any script.
- Bytes, decoded with stdlib `struct` from 8 samples spread across the eras: ranges, units and bit lengths (35-36, tail to 41-44) match gwei balances. Validator 0 holds 32.42 ETH in 2021-01 and 34.72 ETH in 2022-01, then 32.003 ETH after the Capella sweep. 2021-01 has about 48.3k non-pending validators, consistent with 21,063 at genesis plus 4 activations per epoch.
- Decoding and row alignment, checked independently: before 2023-05 nothing is dropped, so sample position equals validator index. Per-validator month-to-month deltas fall in (0, 0.5 ETH) for 99.59-99.85% of validators, with a median of +0.147 ETH/month in 2022, consistent with the historical APR. A mis-decoded dictionary or misaligned rows would produce random deltas.
- NULL and 0 mean the same state: 1,384,006 NULL rows in 2026-06 vs 1,413,129 zero rows in 2026-07, with kept counts continuing on trend (907,962 → 890,250).
- Near-duplication: 4.3-5.2% of values repeat between consecutive post-Capella months (0.08% in 2021).
- Rights: I fetched the xatu-data README and the `canonical_beacon_` schema page myself; the CC BY 4.0 data license covers the public parquet exports.
- Novelty: the `novelty.py` URL, term and breadth-key searches turn up no accepted, registry or downstream overlap. The only other `data.ethpandaops.io` recipe is the staging draft `xatu_mev_relay_builder_bid_value_wei_u64`, which reads a different table and a different quantity.
- One documentation nit, not blocking: the README says values "typically sit near 32.00e9 to 32.02e9 gwei". That holds after Capella but understates the pre-Capella months, whose medians are 32.2-33.9e9.
