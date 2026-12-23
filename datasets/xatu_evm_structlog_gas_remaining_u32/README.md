# xatu_evm_structlog_gas_remaining_u32

Ethereum mainnet **EVM remaining-gas execution traces**: the gas still available
to the executing call frame just before every executed opcode step of every
traced transaction of a block (the geth structLogger `gas` field). Source: the
ethPandaOps Xatu public parquet export of
`canonical_execution_transaction_structlog` (CC BY 4.0). One sample per block:
all structlog rows of that block in execution order (`transaction_index`, then
structlog `index`), emitted as little-endian `uint32`.

## Source and license

- Schema: <https://github.com/ethpandaops/xatu-data/blob/master/schema/canonical_execution_.md#canonical_execution_transaction_structlog>.
  `gas` is `UInt64` (parquet INT64, unsigned logical type), as are
  `gas_cost`, `depth` and `transaction_gas`.
- Files: `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_transaction_structlog/100/<C>.parquet`
  (blocks C..C+99, 0.5-1.4 GB each) and
  `.../canonical_execution_transaction/1000/<T>.parquet` (one row group).
- License: the xatu-data README says "This work is licensed under CC BY 4.0"
  and, in its License section, "Code: MIT / Data: CC BY". Attribution:
  ethPandaOps, Xatu data. This is the same host and license as the accepted
  `xatu_*` recipes.

## Relation to `xatu_evm_structlog_program_counter_u16`

The archive and table are the same as the accepted program-counter recipe's,
but the quantity and the source objects differ:

- **Different quantity.** The PC recipe emits the bytecode offset (`uint16`,
  +1/+1+n steps and jumps). This recipe emits the remaining-gas counter
  (`uint32`). Inside a frame it is a decreasing counter whose steps are the
  opcode gas costs: about 74% −3, then −1, −2, −10, −8, and −100/−2100/−2600
  for warm and cold accesses. A CALL drops it sharply to the child's
  allowance. A return jumps it back up. Each transaction resets it to
  `gas_limit − intrinsic`.
- **Disjoint source files.** None of the 40 pinned chunks is one of the
  30 PC chunks. `scripts/structlog_gas.py` holds the PC list and also reads
  `datasets/xatu_evm_structlog_program_counter_u16/chunks.tsv`, and
  `download.sh` aborts if any chunk overlaps. The block offsets differ too:
  C+20 and C+21 here, C+50..C+52 there.
- **Shared code is imported, not copied.** The parquet reader
  `xatu_pq.py` and its synthetic self-test are run from
  `datasets/xatu_evm_structlog_program_counter_u16/scripts/`.
- **No sibling series.** `gas_cost`, `depth` and `operation` are fetched for
  validation only and are never emitted.

## What a sample is (natural record)

One Ethereum block's opcode-level execution trace, the same
`natural_record_kind` as the PC recipe. The block is the protocol's unit of
ordered state transition, and the export partitions by block. Single
transactions are segments of that sequential execution, and many are tiny
(median about 600 steps). Each 100-block chunk contributes two separate block
samples, never a concatenation.

## Homogeneity: one gas-schedule era

- Window: chunks 22,743,600..23,704,000 (blocks 22,743,620 .. 23,704,021,
  about 2025-06-20 .. 2025-11-03). All of it is after Pectra (block
  22,431,084, May 2025) and before Fusaka (2025-12-03 21:49:11 UTC, about
  block 23,935,700). Fusaka's EIP-7825 caps per-transaction gas at 2^24 and
  would change the range of each reset, so it is deliberately not straddled.
  The structlog exports after about 23,721,300 are empty anyway (re-checked
  2026-12-22: 23,750,000 to 23,930,000 are 620/647-byte files).
- The block gas limit rose from 36M to 45M during the window (mid-2025). That
  changes only how large a transaction may be. The opcode gas schedule is the
  same throughout.
- The structlog export in this window omits blob (type 3) and set-code
  (type 4) transactions (see the PC recipe's README). Each sample is therefore
  the complete trace of all type 0/1/2 transactions of the block. The mapping
  is checked per block, never assumed (see below), and each index row records
  `mapping`, `excluded_type3_tx` and `excluded_type4_tx`.

## Width

The source is `UInt64`. Values are bounded by the transaction gas limit,
which is below the block gas limit (≤ 45,000,000 < 2^26), so `uint32` is the
smallest lossless container. The build aborts on any value above 2^32−1
(none are expected), with no clamping. The upper bytes are really used: in the
probe blocks, 80-93% of values exceed 65,535, the maxima were 1.66M and 7.97M,
and the minimum is 0 (exhausted frames). `verify.sh` fails if fewer than 10%
of values exceed `uint16`.

## Scope

`discover.sh` pinned 40 chunks in `chunks.tsv` on 2026-12-22, using HEAD and
footer requests only. Each row has content-length, ETag and Last-Modified for
the structlog object and for its 1000-block transaction object.

- Targets: midpoints of 40 equal slices of 22,731,300..23,716,300. Each target
  takes the first chunk at or after it that is not a PC chunk, whose structlog
  export is at least 10 MB with footer `block_number` statistics spanning
  exactly C..C+99, and whose transaction export spans its full 1000 blocks.
- Two targets moved because the transaction exports are empty or partial
  there: 23,063,700 → 23,078,100 and 23,285,400 → 23,296,100. Both landed one
  chunk after a PC chunk: different blocks, different file.
- Blocks C+20 and C+21 of each chunk: 80 candidate blocks.

## Pipeline

`download.sh` does the following:

1. Runs the synthetic parquet self-test, then `check-chunks` (format and
   disjointness from the PC recipe).
2. For each chunk:
   - checks the size and ETag pins with HEAD;
   - range-fetches the trailer and footer;
   - plans the row groups whose `block_number` [min, max] statistics
     intersect C+20..C+21. A row of block b can only be in such a row group,
     so the set is complete.
   - range-fetches eight structlog column chunks per planned row group:
     `block_number`, `transaction_index`, `index`, `gas`, `gas_cost`,
     `operation`, `depth` and `transaction_gas`;
   - range-fetches seven transaction column chunks: `block_number`,
     `transaction_index`, `gas_limit`, `gas_used`, `transaction_type`,
     `n_input_zero_bytes` and `n_input_nonzero_bytes`;
   - runs `structlog_gas.py check`, which runs the full block validation.

Every range response must be a 206 of exactly the requested length. `.part`
files resume, and stalls are bounded with `--speed-limit/--speed-time`. No
curl call uses `--max-time`. The planned transfer is 581.6 MB of structlog
column chunks, 11.8 MB of footers and about 80 MB of transaction columns,
out of 31.6 GB of remote objects.

### Deviation from the screener's column list

The screener asked for only `gas`, `transaction_index` and `index` (plus
`transaction_gas`). This recipe also fetches:

- **`block_number`**: about 0.1 kB per row group. Row groups span several
  blocks, so this column is the only way to assign rows to blocks.
- **`gas_cost`, `operation`, `depth`**: about 0.8 MB per row group, roughly
  18% of the projection. They feed the exact **gas-cost identity**
  `gas[k+1] = gas[k] − gas_cost[k]` on consecutive same-transaction,
  same-depth steps whose opcode is not CALL/CALLCODE/DELEGATECALL/STATICCALL/
  CREATE/CREATE2. This is the gas counterpart of the PC recipe's opcode-step
  identity. It ties every emitted value to its neighbour, so a decode error,
  a row misalignment between columns or a wrong order cannot pass.
  In the author probe it held on all 1,388,149 checked pairs of blocks
  23,520,020 and 23,520,021, with zero violations. These columns are never
  emitted.

## Build and verify

`build.sh` uses local files only. It decodes, gathers each block's rows from
all covering row groups, stable-sorts by (transaction_index, index) and
validates the block:

- unique keys, and every transaction's index exactly 0..n-1;
- one `transaction_gas` per transaction, and no empty `operation`;
- **canonical cross-check**, the same rule as the PC recipe: structlog
  transaction k is the k-th canonical type 0/1/2 transaction, and its
  `transaction_gas` must equal that receipt's `gas_used`. Every untraced
  type 0/1/2 transaction must have exactly the no-code gas
  21000 + 10·zero + 40·nonzero. The fallback mappings skip only type 3, or
  nothing.
- **gas bounds** per transaction: no step has more gas than step 0, and
  step 0 ≤ `gas_limit − (21000 + 4·zero + 16·nonzero)`.
  - Note: the screener suggested "gas ≤ transaction_gas". That does not
    hold, because `transaction_gas` is the receipt gas_used (the
    cross-check proves it) and the first step routinely has more gas than
    the transaction ends up using.
  - In the probe, step 0 equals that bound exactly for 239 of 243
    transactions. The rest carry access lists or are creations, which
    deduct more intrinsic gas. The exact-match count is logged per block.
- **gas-cost identity** (above), with zero violations allowed;
- at least 1000 steps; a value above 2^32−1 is fatal.

A failing block is dropped whole and logged. Outputs are
`samples/<id>/gas_remaining_u32/block_<B>.bin`, `index/<id>/samples.jsonl`
(`min`/`max` computed from the stored `uint32`) and
`filtered/<id>/ingest_stats.json`.

`verify.sh` re-derives every block independently:

- places each row directly at slot [transaction][index], with no sort;
- re-implements the cross-check (as a type-skipping walk), the gas bounds and
  the identity;
- compares bytes, sha256, index fields, manifest totals and ingest stats;
- rejects degenerate output: < 100 distinct values in a sample, one value
  ≥ 80% of the series, one delta ≥ 95%, fewer than 10% of values above
  `uint16`, or below-floor output;
- prints the delta alphabet summary.

## Author-phase probe results (2026-12-22)

These were run on chunk 23,520,000, blocks 23,520,020 and 23,520,021: 3 row
groups and 12.4 MB of column chunks for both blocks. The full validation
passed, with mapping `skip_type3_type4` for both blocks:

| | block 23,520,020 | block 23,520,021 |
|---|---|---|
| steps | 1,126,977 | 264,681 |
| traced transactions | 168 of 249 | 75 of 123 |
| distinct values | 659,237 | 208,426 |
| max | 1,661,236 | 7,968,932 |
| zlib −9 ratio | 2.84 | 2.86 |

- Delta alphabet over both blocks: 3,297 distinct deltas, of which −3 is
  73.6%, −1 7.0%, −2 6.7%, −10 4.7%, −8 4.5%. 0.12% are positive (call
  returns and transaction resets). The stream is a decreasing sawtooth with
  nested call-frame drops and jumps, not a sorted or increasing
  timestamp-like stream.
- Tamper tests: adding +1 to one gas value, or shifting one structlog index,
  is rejected by both the build and verify paths. A chunk list containing a PC
  chunk is rejected by `check-chunks`.

## Realized output

Build of 2026-12-22 (download 657,139,398 B on disk): all 80 candidate blocks
passed validation, none dropped. 78,124,006 values, 312,496,024 B of `uint32`
(80 samples, median 869,124 values per block, min 171,230 (block 23,679,421),
max 3,570,140 (block 23,507,021); largest value 24,976,932). Every block mapped
with `skip_type3_type4`.

Strict v2 preview (`tools/autocollect/strict_v2.py gate`, 2026-12-22): verdict
STRONG, not redundant. Nearest fdist 0.55 (osf_created_unix_u32), every
neighbour has d_bf > 2; best_bf 141.7 (top op `zl.range_pack`), production gap
−17.2%. The high ratio is genuine: within a block, many transactions run the
same contract code paths, so long delta runs repeat exactly (xz on the deltas
gives 44–110×, xz on the raw values about 7×, zlib about 2.8×).

## Files

- `discover.sh`: author-phase pinning (HEAD and footers only); writes
  `chunks.tsv`.
- `chunks.tsv`: the 40 pinned chunks.
- `scripts/structlog_gas.py`: plan, check, build and verify. It imports
  `xatu_pq` from `datasets/xatu_evm_structlog_program_counter_u16/scripts/`.
