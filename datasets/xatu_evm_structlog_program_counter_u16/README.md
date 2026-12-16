# xatu_evm_structlog_program_counter_u16

Ethereum mainnet **EVM program-counter execution traces**: the bytecode offset
of the executing opcode at every opcode step of every traced transaction of a
block, from the ethPandaOps Xatu public parquet export of
`canonical_execution_transaction_structlog` (CC BY 4.0). One sample per block:
all structlog rows of that block in execution order (`transaction_index`, then
structlog `index`), emitted as little-endian `uint16`.

## Source and license

- Schema: <https://github.com/ethpandaops/xatu-data/blob/master/schema/canonical_execution_.md#canonical_execution_transaction_structlog>.
  The exported parquet files also carry a `program_counter UInt32` column,
  which the online column list omits. The files were written by ClickHouse
  v25.6 before execution-processor v0.3/v0.4, so they have no `synthetic`,
  `call_frame_id` or `gas_used` columns.
- Files: `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_transaction_structlog/100/<C>.parquet`
  (blocks C..C+99, 0.5-1.7 GB, 70-235 row groups of about 1M rows) and
  `.../canonical_execution_transaction/1000/<T>.parquet` (one row group).
- License: the xatu-data README says "This work is licensed under CC BY 4.0"
  and, in its License section, "Code: MIT / Data: CC BY". Attribution:
  ethPandaOps, Xatu data. The host and license are the same as for the four
  accepted `xatu_*` recipes.

## What a sample is (natural record)

One Ethereum block's opcode-level execution trace. The block is the protocol's
unit of ordered state transition, and the structlog export partitions by
block. Individual transaction traces are not used as samples: they are
segments of the block's sequential execution, many are tiny (median about
400-700 steps), and plain transfers have none. The sample is not a
file-level or chunk-level concatenation either: each 100-block chunk
contributes three separate block samples.

Values are `program_counter` exactly as exported. Consecutive steps in one call
frame advance by the opcode width (`+1`, or `+1+n` after `PUSHn`) except at
`JUMP`/`JUMPI` targets. At call boundaries the stream switches to another
contract's offsets. Deployed code is capped at 24,576 bytes (EIP-170) and
initcode at 49,152 (EIP-3860), so values fit `uint16` by protocol. Footer
maxima seen: 24,548.

### Upstream exclusion of blob and set-code transactions (first window only)

In the first populated window (W1, blocks ≤ 23,716,300), the structlog export
does **not** contain EIP-4844 blob transactions (type 3) or EIP-7702 set-code
transactions (type 4). Its `transaction_index` numbers only the type 0/1/2
transactions of the block. Probed by transaction hash on block 23,500,059:
structlog index 55 is canonical index 56, and so on. On chunk 23,028,900 the
offsets step exactly at the type-3 and type-4 transactions. Most of the
excluded transactions do execute code. A W1 sample is therefore **the complete
trace of all type 0/1/2 transactions of the block**. In the realized W1
output (72 blocks) that is 182 of 15,791 canonical transactions excluded, 85
of which execute code.

In the second window (W2, blocks ≥ 24,046,300, after the export gap), the
re-exported files **do** include types 3 and 4. `transaction_index` equals the
canonical index, and the type-3/4 transactions that run code are traced: the
`identity` mapping holds with the gas check on every traced transaction. All
17 W2 blocks that contain type-3/4 transactions are matched by `identity`.
Block 24,209,250 has none, so the two mappings coincide and the first one
(`skip_type3_type4`) is recorded. W2 samples are therefore complete traces of
every transaction of the block. Each index row records `mapping`,
`excluded_type3_tx` and `excluded_type4_tx` (0 for `identity`).

The mapping is never assumed. It is chosen per block as the first of
`skip_type3_type4`, `skip_type3` and `identity` under which every traced
transaction's gas equals its receipt and every untraced transaction is a
no-code transaction. A wrong mapping fails that check at the first excluded
or included code-running transaction.

## Scope

30 chunks are pinned in `chunks.tsv` (size and multipart ETag of each structlog
object and of its 1000-block transaction object). `discover.sh` pinned them on
2026-12-16 using only HEAD and footer requests.

- Availability is listed as 22,731,300..24,294,300. On 2026-12-16, however,
  every structlog export probed from about 23,721,300 to 24,041,300 is an empty
  620-byte file (24,000,000 is 647 bytes with 0 row groups). The transaction
  exports 23,285,000..23,295,999 are also empty or partial.
- The targets are therefore spaced evenly over the two populated windows,
  W1 = 22,731,300..23,716,300 and W2 = 24,046,300..24,294,200, laid end to
  end. Each target takes the first chunk at or after it whose structlog
  export is at least 10 MB with footer statistics spanning exactly C..C+99, and
  whose transaction export spans its full 1000 blocks. Three targets moved:
  23,071,400 → 23,078,000, 23,156,400 → 23,157,000 and 23,284,000 → 23,296,000.
- Blocks C+50, C+51 and C+52 of each chunk: 90 candidate blocks, from block
  22,731,350 (about 2025-06-18) to 24,294,252 (about 2026-01-22), spanning
  the Fusaka upgrade.
- Blocks per chunk: three consecutive blocks share boundary row groups, so the
  projection stays at about 1.2-1.5x the kept rows.

## Pipeline

`download.sh` does the following:

1. Runs the synthetic self-test of the parquet reader.
2. Fetches the decoder reference and checks it: the 624,599-byte
   `program_counter` chunk of row group 60 of chunk 23,500,000, sha256-pinned,
   which must decode to 305,150 values starting 7743, 7748, 7756, 7763.
3. For each chunk:
   - checks the size and ETag pins with HEAD;
   - range-fetches the trailer and footer;
   - plans the row groups whose `block_number` [min, max] statistics
     intersect C+50..C+52. A row of block b can only be in such a row group,
     so the set is complete.
   - range-fetches seven column chunks per planned row group: `block_number`,
     `transaction_index`, `index`, `program_counter`, `operation`, `depth`
     and `transaction_gas`;
   - range-fetches six column chunks of the transaction object;
   - runs `structlog_pc.py check`.

Every range response must be a 206 of exactly the requested length. Partial
`.part` files resume, and stalls are bounded with `--speed-limit/--speed-time`.
The expected transfer is about 605 MB, out of 26.8 GB of remote objects.

`build.sh` uses local files only. It decodes, gathers each block's rows from
all covering row groups (a transaction's steps are scattered over adjacent row
groups), and stable-sorts by (transaction_index, index). It then validates the
block:

- unique keys, and every transaction's index exactly 0..n-1;
- one `transaction_gas` per transaction, and no empty `operation`;
- **canonical cross-check**: structlog transaction k is the k-th canonical
  type 0/1/2 transaction. Its `transaction_gas` must equal that receipt's
  `gas_used`. Every type 0/1/2 transaction without structlog rows must have
  exactly the no-code gas 21000 + 10·zero_bytes + 40·nonzero_bytes (the
  EIP-7623 floor of a transaction that runs no opcode), so no code-executing
  transaction is missing. Fallback mappings skip only type 3, or nothing.
- **opcode-step identity** on every consecutive same-transaction, same-depth
  pair: `PUSHn` → pc+1+n, `JUMP` → `JUMPDEST`, `JUMPI` → `JUMPDEST` or pc+1,
  frame exits skipped, any other opcode → pc+1. Zero violations are allowed.
  This directly validates both the decoded values and the reconstructed
  order.
- at least 1000 steps.

A failing block is dropped whole and logged. A value above 65535 aborts the
build. Outputs are `samples/<id>/program_counter_u16/block_<B>.bin`,
`index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.

`verify.sh` re-derives every block independently. It places each pc directly
at slot [transaction][index] with no sort, and re-implements the cross-check
(as a type-skipping walk) and the opcode-step identity. It then compares
bytes, sha256 and index fields, the manifest totals and the ingest stats, and
rejects degenerate or below-floor output.

## Realized output (build 2026-12-16)

- 90 of 90 candidate blocks kept, none dropped. 82,946,863 values, i.e.
  165,893,726 bytes.
- Per block: median 871,990 values, minimum 67,326, maximum 2,699,543.
  Per-block maxima are 22,128..24,548 and every minimum is 0. Every block
  has at least 13,723 distinct values.
- Mappings: `skip_type3_type4` for 73 blocks (all 72 W1 blocks plus 24,209,250),
  `identity` for 17 blocks (W2).
- Opcode-step identity: zero violations on 82,716,425 checked step pairs.

## Author-phase probe results (2026-12-16)

- Block 23,500,009 (entirely inside row group 7 of chunk 23,500,000) has 90 traced transactions, all complete 0..n-1,
  400,860 steps and 355,316 opcode-step pairs, with 0 violations.
- In row group 7 the transaction hashes map to canonical transactions with
  equal gas. All untraced type 0/1/2 transactions satisfy the no-code gas
  identity.
- On chunk 23,028,900 the mapping that skips types 3 and 4 holds for blocks
  50-52 (422,306 / 547,668 / 580,656 steps), with 0 opcode-step violations on
  about 1.5M pairs.
- Deltas are dominated by +1, +2, +3 (opcode and PUSH widths). zlib -9 on the
  uint16 block bytes gives a ratio of about 2.5.

## Files

- `discover.sh`: author-phase pinning (HEAD and footers only); writes `chunks.tsv`.
- `chunks.tsv`: pinned chunks.
- `scripts/structlog_pc.py`: plan, check, build and verify.
- `scripts/xatu_pq.py` and `scripts/selftest_xatu_pq.py`: pure-stdlib parquet
  reader and its synthetic self-test, copied unchanged from the accepted
  `xatu_execution_tx_gas_used_u32`.
