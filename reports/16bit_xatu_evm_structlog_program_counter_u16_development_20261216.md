# Xatu EVM structlog program-counter uint16 development

## Outcome

Accepted `xatu_evm_structlog_program_counter_u16` from the ethPandaOps Xatu
public parquet export of `canonical_execution_transaction_structlog`
(Ethereum mainnet).

This is the corpus's first instruction-position (program-counter) trace at any
width. The four accepted `xatu_*` recipes come from the same host but hold
economic and accounting quantities: transaction gas_used u32, base fee u64,
validator balances u64 and MEV bid values u64. The nearest trace-like family,
`google_workload_traces_v2_data_addresses_u64`, emits data addresses and
deliberately excludes its PC records. Strict v2 rates breadth STRONG: the
nearest family is `tr_train:gtfs_stop_id` at fdist 0.55, the transformer gap
is 0.0%, and there are no redundant series, sibling clones, fill warnings or
interleave warnings.

## Source and rights

- Structlog source: `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_transaction_structlog/100/<C>.parquet`.
  These are 100-block chunks written by ClickHouse v25.6 with ZSTD, 0.5-1.7 GB each.
- Cross-check source: `.../canonical_execution_transaction/1000/<T>.parquet`. It is used only for validation.
- Pins: 30 structlog chunks and their 30 transaction objects. Each is pinned in
  `chunks.tsv` by content-length and multipart ETag, and download.sh checks
  every pin with a HEAD request.
- Decoder reference: the program_counter column chunk of row group 60 of chunk 23,500,000.
  - 624,599 B, sha256 `b8a61cfb…2102`.
  - Decodes to 305,150 values starting 7743, 7748, 7756, 7763.
  - The decoded u16 hash is `464a5077…e46e`.
- License: CC BY 4.0. The xatu-data README says "This work is licensed under CC
  BY 4.0", and its License section says "Data: CC BY". Attribution:
  ethPandaOps, Xatu data. Host, publisher and license are the same as for the
  four accepted `xatu_*` recipes.
- Hashes, addresses, calldata and return data are never fetched. The emitted
  values are bytecode offsets, so there is no personal data.

## Shape and conversion

**What a sample is.** One sample is one block's opcode-level execution trace:
the program counter of every executed step of every traced transaction, in
`(transaction_index, structlog index)` order. The block is the protocol's
atomic ordered state transition and the `debug_traceBlock` unit.
- Transactions inside a block run in sequence on shared state, so they are
  segments of one execution rather than independent records.
- Per-transaction traces have a median of about 601 steps.
- The samples are finer than the 100-block file partition: each chunk gives
  three separate blocks, C+50..C+52.

**Download.** download.sh range-fetches only the needed data:
- the footer of each structlog file, then seven column chunks of each row
  group whose block_number statistics intersect the selected blocks (four row
  groups per block at the median);
- six columns of the transaction object.

Every range response must be HTTP 206 with exactly the requested length. The
transfer was 600,911,766 B out of about 26.8 GB of remote objects.

**Decoding.** A pure-stdlib parquet reader decodes the column chunks: Thrift
compact, `compression.zstd`, a PLAIN dictionary plus RLE_DICTIONARY pages. It
is byte-identical to the accepted `xatu_execution_tx_gas_used_u32` reader
apart from one docstring line, and its synthetic self-test passes.

**Emitting.** The UInt32 `program_counter` values are packed as `<H`
unchanged. Any value above 65535 aborts the build; there is no clamping.
`operation`, `depth` and `transaction_gas` are used only for validation.

**Block validation.** A block that fails any check is dropped whole and
logged. All 90 passed.
- Unique keys, and every transaction's index exactly 0..n-1.
- One transaction_gas per transaction.
- Receipt cross-check: each traced transaction's gas must equal its receipt
  gas_used. Every untraced transaction must have exactly the no-code gas
  (21000 + 10·zero + 40·nonzero bytes).
- Opcode-step identity on consecutive same-frame steps: PUSHn→pc+1+n,
  JUMP→JUMPDEST, JUMPI→JUMPDEST or pc+1, everything else pc+1.

**Upstream scope note.** The two export windows differ in which transactions
are traced.
- First window (blocks ≤ 23,716,300, 72 blocks): the export omits blob (type 3)
  and set-code (type 4) transactions. That is 182 of 15,791 canonical
  transactions, 85 of which run code. These samples are complete traces of
  every type 0/1/2 transaction.
- Second window (blocks ≥ 24,046,300, 18 blocks): every transaction is traced.
- The mapping is chosen per block by the gas cross-check and recorded in the
  index: `skip_type3_type4` for 73 blocks, `identity` for 17.

## Accepted output

| Measure | Value |
|---|---|
| Candidate blocks | 90 (30 chunks × 3), 0 dropped |
| Block range | 22,731,350 .. 24,294,252 (about 2025-06-18 .. 2026-01-22) |
| Primary samples | 90 |
| Primary values | 82,946,863 |
| Primary bytes | 165,893,726 |
| Values per sample (min / median / max) | 67,326 / 871,989.5 / 2,699,543 |
| Value range | min 0 in every block; per-block max 22,128 .. 24,548 |
| Distinct values | 24,508 overall; at least 13,723 per block |
| Top value share | 0.15% (value 0) |
| Opcode-step pairs checked | 82,716,425, 0 violations |

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Reproducibility:** I re-ran `verify.sh` myself; it exited 0 in 2:14 with
  `verify_summary=ok`. build.sh and verify.sh use local files only: grep found
  no curl or urllib in either. download.latest.log records 30 of 30 chunks
  with a valid block.
- **Bytes:** I decoded five samples across both windows with `struct`.
  - Traces start 0,2,4,5,7,8,9,12, the Solidity `6080604052` prologue.
  - Top deltas are +1 (about 70%), then +2, +3, +5, +21 and +33 (PUSH20/PUSH32
    widths).
  - 11-17% of values are at or above 16,384, so the uint16 width is honest and
    not hollow.
  - zlib -9 ratio per block is 2.5-3.9.
  - Not near-duplicates: compressing two adjacent blocks together gains only
    0.6% with zlib, and aligned 64-byte window overlap is 0.18 for adjacent
    blocks against 0.11 for distant ones.
  - All 90 sha256 values are distinct.
- **Index:** 72 + 1 rows use `skip_type3_type4` and 17 use `identity`. The
  excluded type 3/4 counts sum to 118/64, matching the 182 of 15,791 stated in
  the manifest.
- **Rights:** I opened the xatu-data README myself and confirmed "Data: CC BY"
  and "This work is licensed under CC BY 4.0". The scripts contain no
  credentials.
- **Novelty:** `novelty.py --url` matches only the four accepted Xatu recipes,
  which hold different tables. Terms structlog, program_counter, opcode, evm,
  bytecode, "program counter", "instruction pointer" and "instruction address"
  give no hits outside this staging recipe. `--type`/`--instrument` return 0
  members. I label this `new_quantity` rather than `new_modality` because the
  source is known and memory-address execution traces already exist at 64 bits.
- **Residual limitations (accepted):**
  - First-window samples omit type 3/4 transactions; this is disclosed per
    sample.
  - The no-code gas check cannot detect a missing transaction that runs code
    but whose gas_used sits exactly at the EIP-7623 calldata floor. This is an
    edge case and does not affect value authenticity.
