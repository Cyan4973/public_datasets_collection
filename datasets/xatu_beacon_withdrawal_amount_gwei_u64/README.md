# xatu_beacon_withdrawal_amount_gwei_u64

Ethereum mainnet **consensus-layer withdrawal amounts** (gwei). The recipe takes every
withdrawal in every canonical beacon block whose slot started in calendar 2024 (UTC). There is one
sample per UTC day (366 samples, about 114k withdrawals each). Values are little-endian `uint64` in
`withdrawal_index` order, which is the protocol's validator-sweep order.

- Source: ethPandaOps Xatu public parquet exports, table `default.canonical_beacon_block_withdrawal`,
  daily partitions
  `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_block_withdrawal/2024/M/D.parquet`
  ([schema page](https://github.com/ethpandaops/xatu-data/blob/master/schema/canonical_beacon_.md#canonical_beacon_block_withdrawal)).
  Paths are not zero-padded; `2024/06/01` returns 404.
- License: CC BY 4.0 for the data. The xatu-data README says "This work is licensed under CC BY 4.0" and
  "License: Code: MIT; Data: CC BY" (re-read 2026-12-19). The accepted `xatu_beacon_validator_balances_gwei_u64`,
  `xatu_execution_block_base_fee_per_gas_wei_u64` and `xatu_mev_relay_builder_bid_value_wei_u64` recipes use the
  same host and license.

## Quantity

Since Capella (EIP-4895), each block's execution payload carries up to 16 `Withdrawal` records. The consensus
layer produces them automatically: a sweep walks the validator set in index order, and for each validator
with 0x01 withdrawal credentials it emits one of two withdrawals:

- a **partial withdrawal** (skim) of `balance - 32 ETH` when the balance exceeds 32 ETH. These are the
  rewards accumulated since the sweep last passed, which takes several days with about 1M validators. In
  2024 most skims are 0.016-0.06 ETH, so 1.6e7-6e7 gwei and 24-26 bits.
- a **full withdrawal** of the whole balance once an exited validator becomes withdrawable. That is about
  32 ETH = 3.2e10 gwei, 35-36 bits. Across the year, the number of values >= 2^32 per day ranges from 66
  (2024-01-11) to 11,049 (2024-01-12, an exit wave). The median is 908 per day (interquartile 529 to 1,528).

Small residual balances, slashed validators and topped-up validators give rarer amounts between these two.
`Withdrawal.amount` has the spec type `Gwei` (uint64).

The window is calendar 2024 only. It is the steady state after the Capella launch backlog (April-May 2023:
mass first skims and exits) and before Pectra (2025-05-07). Pectra's EIP-7251 0x02 compounding credentials
and EIP-7002 EL-triggered partial withdrawals change the amount distribution. 2024-01-01 .. 2024-03-13
blocks are Capella and the rest are Deneb (the `block_version` footer statistics show 72 Capella days,
2024-03-13 mixed, and 293 Deneb days). Deneb did not change the withdrawal rules (EIP-4895 sweep,
`MAX_WITHDRAWALS_PER_PAYLOAD = 16`, `MAX_VALIDATORS_PER_WITHDRAWALS_SWEEP = 16384`), so the whole year is
one regime. Inside the year there is only a slow drift: the validator set grows, the sweep period
lengthens, and skims grow slightly.

### Why uint64 and not uint32

uint64 is the protocol type, and it is the narrowest lossless width. Full exits (about 3.2e10 gwei) exceed
2^32 every day. Over the full build, 459,497 of 41,871,925 values (1.10%) are >= 2^32, and the per-day share
ranges from 0.06% (2024-01-11) to 9.7% (2024-01-12). Partial
skims fit in about 25 bits, so most values leave their upper 4 bytes at zero. That follows from what the
data measures; it is not a widening artefact. build and verify report the exact year-wide share >= 2^32
and the bit-length histogram (`filtered/<id>/ingest_stats.json`).

Bit-length distribution over the full build (41,871,925 values, from build/verify `ingest_stats.json`):
12-23 bits 301,897; 24 bits 514,089; **25 bits 37,944,298 (90.6%)**; 26 bits 2,359,333; 27-28 bits 288,895;
29-33 bits 6,428; 34 bits 2; **35 bits 456,302**; 36 bits 681. min 2,150, max 64,051,360,405.

### Not the same material as the balances family

`xatu_beacon_validator_balances_gwei_u64` (and downstream `balance_gwei_u64`) is the per-epoch balance
vector of every validator: about 3.2e10 everywhere, 35 bits, near-constant upper bytes, in validator order.
Skims are derived from balances (balance - 32 ETH), but the emitted stream is different material: narrow
25-bit reward increments in sweep order with sparse 35-bit exit spikes. The early Strict v2 gate on the
12 sampled days returned **OK**, not a clone. Against `balance_gwei_u64` the result was fdist 0.27-0.31,
d_bf 8.8% and c_top3 8.8-9.1%; the clone thresholds are < 0.15, < 5% and < 10%, and all four criteria must
hold. The nearest family was `ia_item_size_bytes` (fdist 0.174). The best depth-3 ratio was 3.14
(`zl.field_lz`), with production gap -0.08%.

## Files

- `discover.sh` (author phase) range-GETs the last 16 KiB of each 2024 daily object and pins `days.tsv`.
  For each day it records object size, ETag (the object's MD5), Last-Modified, footer length, num_rows,
  row-group count, and the slot / withdrawal_index footer min/max. All 366 objects (817,686,519 B in
  total) have one row group. On every day `windex_max - windex_min + 1 == num_rows`, and every day starts
  at the previous day's max + 1: 41,871,925 withdrawals form one contiguous index run.
- `download.sh` uses **footer-driven range projection**. For each day it fetches the exact footer (pinned
  length), then only the `slot` (about 34 KB), `withdrawal_index` (about 550 KB) and `withdrawal_amount`
  (about 510 KB) column chunks of each row group. That is 401,172,511 B in total. `withdrawal_index` is
  needed because rows are shuffled inside each slot in the Xatu files.
  - Every response must be HTTP 206 with the requested Content-Range, the pinned object size and the
    pinned ETag. A re-export upstream is therefore a hard error rather than a silent mix.
  - Every day is then fully decoded and checked (see below) before `<day>.ok` is written. A rejected day
    is deleted and retried, with up to 6 passes.
  - The sha256 of each accepted chunk goes to `downloads/<id>/days_realized.tsv`.
  - curl runs in one sequential process per batch of 150 requests, with stall-based limits
    (`--speed-limit 1024 --speed-time 120`) and retries. There is no `--max-time` on the transfers.
- `build.sh` decodes each day and writes the samples, the index and the ingest stats:
  - It sorts the rows by `withdrawal_index`; slot is checked to be non-decreasing along it.
  - It writes `samples/<id>/withdrawal_amount_gwei_u64/day_YYYY-MM-DD.bin` and the index.
  - `filtered/<id>/ingest_stats.json` records, per day: blocks, blocks with the full 16 withdrawals,
    slots without withdrawals (missed slots), index gaps, values >= 2^32, min, max, distinct values,
    bit-length histogram and sha256. A year summary is included.
  - Checks shared by download and build:
    - the footer equals the pins
    - complete page decodes with exact counts
    - the decoded amount bytes reproduce the footer FLBA min/max statistics
    - the UInt128 high 8 bytes are zero (otherwise fatal)
    - every amount is > 0
    - every slot is inside the day (Xatu partitions on `slot_start_date_time`; a day is 7,200 slots from
      `ceil((t_day - genesis)/12)`)
    - `withdrawal_index` strictly increases
    - no block has more than 16 withdrawals
  - Exact duplicate rows would be dropped and counted; conflicting duplicates are fatal. The pins
    suggest there are none.
- `verify.sh` re-derives each day another way and cross-checks everything:
  - It re-checks every chunk's sha256.
  - It re-derives each day through a different ordering path: group by slot, then sort each block by
    index.
  - It compares stored bytes, index fields, ingest stats and manifest totals.
  - It requires the whole year's `withdrawal_index` to be one contiguous run, with no gap, no duplicate
    and no day-boundary jump.
  - It requires per day at least 100,000 values and 1,000 distinct values, and no value filling >= 80%
    of the day; across the year it requires at least one value >= 2^32.
- `scripts/xatu_pq.py` is the pure-stdlib parquet reader, copied unchanged in code from the accepted
  base-fee recipe.
- `scripts/selftest_xatu_pq.py` adds `withdrawals_cases()` to the base-fee self-test cases. Its synthetic
  data has unsigned INT32 slot/index values crossing 2^31, FLBA(16) UInt128 amounts up to 2^64-1, and
  rows shuffled inside each block. These must round-trip exactly, and sorting by index must restore sweep
  order. The UInt128 converter must reject non-zero high bytes and wrong lengths.
- `scripts/withdrawals.py` holds discovery pinning, download acceptance, build and verify.

## Expected scope

366 samples (one per UTC day of 2024), 41,871,925 values, 334,975,400 bytes. Per day there are 110,736
to 114,912 withdrawals: 16 per proposed block, and missed slots carry none. Realized build: 2,616,996
blocks with withdrawals. All but one carried the full 16. The exception is one block on 2024-04-17 with 5
withdrawals, where the sweep hit the 16,384-validator cap before it found 16 eligible validators. There
were 0 index gaps, 0 duplicates and 0 jumps across day boundaries. 18,204 of 2,635,200 slots (18 to 279
per day) had no withdrawals, because they were missed. Each day has 84,661 to 108,368 distinct values.

## Author-phase evidence

- 2024/6/1.parquet: 2,111,849 B, MD5 of the full object = ETag `1f88cc655220d30addfce3803456fb49`.
  It has 114,656 rows over 7,166 blocks of 16 out of 7,200 slots. min 61,593, max 35,340,983,581,
  313 values >= 2^32, and the UInt128 high bytes are always zero.
- The 12 days fetched with this recipe's range machinery (the 15th of each month) all passed the
  download semantic check and a partial build + verify. On those 12 days verify rejected a flipped
  sample byte and a flipped chunk byte.
