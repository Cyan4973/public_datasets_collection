# Xatu beacon-chain validator balances (gwei, uint64)

This recipe collects Ethereum consensus-layer (beacon chain) validator balances. It
takes one complete validator-registry snapshot per month, from 2021-01 to 2026-12
(72 samples). Each sample is the `balance` column (gwei, ClickHouse `Nullable(UInt64)`)
of ethPandaOps Xatu's `canonical_beacon_validators` table for one epoch. The sample keeps
every validator whose balance is non-NULL and non-zero, sorts the rows by validator
index, and writes them as raw little-endian uint64.

- Source: <https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_validators/YYYY/M/D/H.parquet>.
  The schema is documented in
  [`schema/canonical_beacon_.md`](https://github.com/ethpandaops/xatu-data/blob/master/schema/canonical_beacon_.md).
- License: CC BY 4.0. The xatu-data README says "This work is licensed under CC BY 4.0",
  and its License section says "Code: MIT, Data: CC BY".
- Values typically sit near 32.00e9 to 32.02e9 gwei (35 bits). Reward accrual changes the
  low ~20-27 bits. After Pectra (2025-05), compounding validators reach up to ~2048 ETH
  (~2^41 gwei). The index order follows deposit/activation cohorts, consolidation eras and
  withdrawal sweeps. That order is the structure of the record, so it is preserved.

## Selection (same rule for every month)

| step | rule |
|---|---|
| file | the first non-empty hourly export of the month, starting at hour 00 UTC on the 1st. Every month uses `YYYY/M/1/0` except 2025-03: Xatu's 2025-03-01 hourly exports all have 0 rows, so that month resolves to `2025/3/2/0` |
| epoch | the smallest epoch in the file, taken from the row-group `epoch` min statistics. This is the first epoch starting in that hour |
| row groups | every row group whose epoch [min, max] contains the target. An epoch spans 1-3 row groups, and boundary groups mix two epochs |
| rows | rows with `epoch == target`. Their validator indices must be unique and exactly `0..N-1`, i.e. the complete registry. Otherwise the build fails |
| kept | `balance` is not NULL and not 0. Exports up to 2026-06 store exited/withdrawn validators as NULL (first seen 2023-05, after Capella), and exports from 2026-07 store them as 0. No month mixes the two. Both are dropped and counted |
| output | kept balances sorted by validator index, `<u8`, file `<YYYY-MM>_epoch<epoch>.bin` |

`effective_balance` is excluded: it is a 1-ETH lattice dominated by 32e9. The status,
epoch, withdrawal and collector metadata columns are excluded too.

## Download (footer-driven range projection)

`months.tsv` is produced by `discover.sh`, which transfers footers only. It pins every
file's path, size, ETag, Last-Modified and the sha256 of the exact footer, plus the
derived plan: target epoch, row groups and chunk bytes. For each month, `download.sh`
does the following:

1. range-GETs the exact footer, and requires the pinned size (from Content-Range), the
   pinned ETag and the pinned footer sha256. A re-exported file is rejected.
2. re-derives the plan from the footer statistics, and requires it to equal the pin.
3. range-GETs only the `epoch`, `index` and `balance` column chunks of those row groups,
   checking the ETag and length on each. It never fetches the other columns, including
   `meta_client_*` and geo.
4. decodes every chunk and requires the row count, null count and min/max to match the
   footer metadata.

The total is about 735 MB (732,305,278 chunk bytes + 2,998,666 footer bytes), out of
~7.6 GB of whole files. The 2021-2023 files have few row groups, so their single selected
row group holds all ~9 epochs of the hour. That over-fetch cannot be avoided at row-group
granularity.

## Decoding

`scripts/xpq.py` is a pure-stdlib parquet reader for this case: flat INT32/INT64 columns,
REQUIRED or OPTIONAL. It handles RLE/bit-packed definition levels, dictionary pages
followed by RLE_DICTIONARY pages with PLAIN fallback, and data pages v1 and v2. It
supports codecs UNCOMPRESSED and ZSTD; ZSTD goes through Python 3.14's
`compression.zstd`, which is part of the standard library. It is derived from the
accepted `minipq.py`. `scripts/selftest_xpq.py` writes synthetic ZSTD parquet with an
independent writer. That parquet has a target epoch spanning two row groups, mixed
epochs, shuffled indices, NULLs and zeros. The test checks byte-exact decoding and
extraction, and also checks that a corrupted page and a duplicate validator index are
rejected. download.sh, build.sh and verify.sh each run it first.

## Run

```bash
bash staging/xatu_beacon_validator_balances_gwei_u64/download.sh
bash staging/xatu_beacon_validator_balances_gwei_u64/build.sh
bash staging/xatu_beacon_validator_balances_gwei_u64/verify.sh
```

Outputs:

- samples: `.data/samples/xatu_beacon_validator_balances_gwei_u64/balance_gwei_u64/`
- index: `.data/index/xatu_beacon_validator_balances_gwei_u64/samples.jsonl`
- per-month counts (registry size, NULL, zero, kept, distinct, median, max): `.data/filtered/xatu_beacon_validator_balances_gwei_u64/build_stats.json`
- logs: `.data/logs/xatu_beacon_validator_balances_gwei_u64/`

`verify.sh` re-derives each sample through a separate per-row code path and compares the
bytes. It cross-checks the index, the stats and the manifest totals. It rejects a sample
that has fewer than 1,000 values, fewer distinct values than 5% of its count, one value
covering 80% or more, a median outside 31-2048 ETH, or a maximum that fits in 32 bits. It
also rejects a registry that shrinks from one month to the next.

## Realized scope

The build produced 72 samples holding 50,871,493 values, or 406,971,944 bytes. Registry sizes
grow from 67,304 (2021-01) to 2,416,298 (2026-12). Kept counts grow from 67,304 to a peak of
1,102,228 (2025-08), then fall to 771,246 (2026-12) as exits and post-Pectra consolidations
empty validators. A total of 23,991,330 NULL rows (2023-05..2026-06) and 8,992,739 zero rows
(2026-07..2026-12) were dropped. Per-month distinct values range from 48,244 (2021-01) to
1,014,211. The largest single-value share is 28% (2021-01: exactly 32e9 for pending
validators); it is below 1% in most months after 2023. Since 2025-06 the maximum balance has
been around 2049 ETH (compounding validators). In 2025-12, 2026-03 and 2026-05 a single
validator holds 15k-72k ETH. That is likely a large top-up not yet removed by the withdrawal
sweep; it is kept as source data.
