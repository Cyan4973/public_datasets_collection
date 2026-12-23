# Xatu EVM structlog remaining-gas uint32 development

## Outcome

Accepted `xatu_evm_structlog_gas_remaining_u32`: Ethereum mainnet EVM remaining-gas execution traces. Each value is the gas still available to the executing call frame just before an opcode step runs: the geth structLogger `gas` field, as exported by the ethPandaOps execution-processor.

This family is distinct from the accepted `xatu_evm_structlog_program_counter_u16`:

- **Same table, different quantity and width.** That recipe emits 16-bit bytecode offsets. This one emits a 32-bit decreasing gas counter. Inside a frame its steps are the opcode costs; calls make sharp drops, returns make jumps, and each transaction resets it.
- **Different source files.** None of the 40 pinned 100-block chunks is one of the program-counter recipe's 30. `download.sh` enforces this against that recipe's `chunks.tsv`.

## Source and rights

- **Source:** `https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_execution_transaction_structlog/100/<C>.parquet` (0.5–1.4 GB each).
- **Cross-check source:** `.../canonical_execution_transaction/1000/<T>.parquet`, used for validation only.
- **Pins:** 40 structlog objects and 40 transaction objects in `chunks.tsv`, each pinned by content-length, multipart ETag and Last-Modified. The objects were exported July–September 2025.
- **License:** CC BY 4.0. The xatu-data README says "This work is licensed under CC BY 4.0", and its License section says "Data: CC BY". The schema page documents the exact chunk-file paths. Access is anonymous HTTPS with Range support.

## Shape and conversion

**Natural record.** One block's opcode-level execution trace: every structlog row of every traced transaction, in (transaction_index, structlog index) order.

**Selected blocks.** Blocks C+20 and C+21 of 40 chunks, spread evenly over the populated pre-Fusaka window (blocks 22,743,620 – 23,704,021, about 2025-06-20 to 2025-11-03). The window is entirely post-Pectra and pre-EIP-7825.

**Download.** Footer-driven projection fetches only the needed column chunks of the row groups that cover the selected blocks:

- emitted: `gas`;
- validation only: `block_number`, `transaction_index`, `index`, `gas_cost`, `operation`, `depth`, `transaction_gas`.

The download is 657 MB on disk, out of 31.6 GB of remote objects.

**Conversion.** UInt64 `gas` is written unchanged as little-endian uint32. A value above 2^32−1 aborts the build.

**Block validation (a failing block is dropped whole):**

- contiguous per-transaction index 0..n−1;
- canonical receipt cross-check (`transaction_gas` = receipt `gas_used`, and every untraced transaction has exactly the no-code gas);
- first-step gas ≤ gas_limit − intrinsic, and no step above the first;
- exact identity gas[k+1] = gas[k] − gas_cost[k] on consecutive same-depth, non-CALL/CREATE steps;
- no synthetic rows.

**Upstream limit.** The upstream export omits type-3 and type-4 transactions in this window, the same as for the accepted PC recipe. Each index row records this.

## Accepted output

| | |
|---|---|
| Primary samples | 80 (0 dropped) |
| Primary values | 78,124,006 |
| Primary bytes | 312,496,024 |
| Minimum sample | 171,230 values (block 23,679,421) |
| Median sample | 869,124 values |
| Maximum sample | 3,570,140 values (block 23,507,021) |
| Value range | 0 – 24,976,932; 92.9% > 65,535 |
| Distinct values | 9,875,573; top value share 0.00% |

- **Deltas:** −3 72.7%, −2 7.3%, −1 7.0%, −8 4.7%, −10 4.6%; 81,358 distinct deltas; 0.14% positive.
- **Validation totals:**
  - first-step gas equals gas_limit − intrinsic for 10,394 of 10,807 traced transactions;
  - the gas-cost identity was checked on 77,899,502 pairs, with 0 violations;
  - every block mapped `skip_type3_type4`.
- **Aggregate decoded SHA-256** (samples in index order): `297674868e1ae14569c83583793c9ce35d94c34f343f49aca7a59fe2d1e7ed6b`.
- **Strict v2:** STRONG, not redundant.
  - best_bf 141.7 (`zl.range_pack`), production gap −17.2%.
  - Nearest neighbour `osf_created_unix_u32` at fdist 0.55 (d_bf 3.97).
  - No sibling, fill or interleave warnings.

## Judge checks

- `tools/autocollect/gate.py`: PASS, with no warnings.
- `verify.sh`, run by the judge: exit 0 (2m33s), with an independent placement-based re-derivation and a byte-for-byte comparison of all 80 samples.
- **Bytes.** I read all 80 samples with `struct`. Sizes, sha256 and min/max match the index, and all sha256 are distinct.
  - The bit-length histogram peaks at 17–20 bits, so the u32 width is honest.
  - The samples start at plausible gas_limit − intrinsic values and step by real opcode costs (−3, −10 for JUMPI, −2100 for cold SLOAD).
  - zlib ~2.8× and xz ~7× are consistent across blocks.
- **Rights.** I fetched the xatu-data README and the schema page myself: "Data: CC BY", and the exact object paths are documented.
- **No network in build.** No network calls appear in build.sh, verify.sh or structlog_gas.py, and no credentials appear in any script.
- **Disjointness.** I computed the chunk overlap with `datasets/xatu_evm_structlog_program_counter_u16/chunks.tsv`: none.
- **Novelty.** I ran novelty.py through a /tmp wrapper, because novelty.py crashes on a malformed bracketed URL in some other recipe; that is a tooling bug, not a recipe defect. There are no `gas_remaining` or measurement-type matches in any layer. I labelled this `new_quantity`, not a new modality.
