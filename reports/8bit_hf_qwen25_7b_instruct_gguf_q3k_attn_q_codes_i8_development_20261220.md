# Qwen2.5-7B-Instruct GGUF Q3_K attn_q weight-code int8 development

## Outcome

Accepted `hf_qwen25_7b_instruct_gguf_q3k_attn_q_codes_i8`: the native llama.cpp Q3_K 3-bit k-quant weight codes of the attention query projection of every transformer block in Qwen's official `qwen2.5-7b-instruct-q3_k_m.gguf`.

This is new content in a known modality: quantized LLM weight codes. The local corpus already has six relatives at 8 bits:
- ternary BitNet (3 symbols)
- GPTQ int4 and MXFP4 E2M1 (16)
- GGUF Q6_K (64)
- FP8 and Q8_0 (256)

Q3_K contributes the first 8-level signed alphabet. It has a format-specific motif: each 16-weight sub-block's largest-magnitude weight lands on the unpaired code -4, so -4 (7.37%) outweighs -3 (5.63%).

Strict v2 measured STRONG:
- nearest family `hf_bitnet_b158_2b4t_ternary_weights_i8` at fdist 0.548, d_bf 0.62
- best_bf 2.81, top op `zl.tokenize_numeric`, transformer gap -0.2%

## Source and rights

- Source: Hugging Face `Qwen/Qwen2.5-7B-Instruct-GGUF`, revision `bb5d59e06d9551d752d08b292a50eb208b07ab1f` (lastModified 2024-09-20), the official release of the Qwen organization.
- Object: `qwen2.5-7b-instruct-q3_k_m.gguf`, 3,808,391,072 B, LFS sha256 `a96b1617…1cca5e`. The download checks it with a HEAD (`x-linked-size`, `x-linked-etag`).
- Header range 0–5,953,439 is pinned by sha256 `5ad5ff1e…2752`. Per-slice sha256 values are recorded in `downloaded_tensors.tsv`.
- License: Apache-2.0. The pinned model card front matter says `license: apache-2.0`, and the repo ships the full Apache License 2.0 text. Both files are pinned by size and sha256. A live Hub API probe confirms `cardData.license = apache-2.0` and `gated: false`.

## Shape and conversion

Each natural record is one complete GGUF tensor `blk.N.attn_q.weight` (ggml type 11, dims [3584, 3584]), 50,176 blocks × 110 B = 5,519,360 B.

Codes are unpacked as in llama.cpp `dequantize_row_q3_K`, for element e = 128n + 32j + l:

`q = ((qs[32n+l] >> 2j) & 3) - (hmask[l] bit (4n+j) ? 0 : 4)`

They are written as int8 in tensor element order (row-major [out, in]).

Not collected:
- the f16 super-block `d` and the 6-bit sub-block scales
- `attn_k` (512-row GQA regime), `ffn_gate`/`ffn_up`, the Q4_K/Q5_K tensors, biases, norms and embeddings

## Accepted output

- Series: `qwen25_7b_instruct_q3k_attn_q_codes_i8` (int8, primary, native_numeric)
- Primary samples: 28 (layers 0–27; the full attn_q population)
- Values per sample: 12,845,056
- Primary values = bytes: 359,661,568
- Download: 154,542,080 tensor bytes + 5,953,440 header bytes + 17 KB license files

Aggregate code counts:

| code | -4 | -3 | -2 | -1 | 0 | +1 | +2 | +3 |
|---|---|---|---|---|---|---|---|---|
| count | 26,505,645 | 20,235,464 | 37,753,624 | 63,842,178 | 85,416,810 | 63,863,244 | 37,773,657 | 24,270,946 |

Aggregate H0 is 2.834 bits.

Per-layer statistics:
- H0: 2.381 (blk.1) to 2.873 (blk.0); the other 26 layers lie in [2.786, 2.873]
- mode share: 0.211–0.468 (mode always 0)
- -4 share: 0.0671–0.0751

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself and it passed in 41 s. It re-packs all 28 samples byte for byte against the source hmask/qs planes, runs the literal decode on every 97th block, and recomputes stats and manifest totals.
- **Header:** parsed independently in /tmp.
  - 339 tensors: 113 Q3_K, 81 Q4_K, 3 Q5_K, 1 Q6_K, 141 F32.
  - All 28 `attn_q.weight` tensors are type 11 [3584, 3584]; blk.0 is at absolute byte 353,216,416.
  - No imatrix keys.
- **Independent decode:** my own decoder, indexed from the element position, matched the stored codes on 400 random blocks in each of layers 0, 1, 5, 13, 22 and 27, with 0 mismatches. I also checked the recipe's literal port line by line against the llama.cpp C source: block struct, mask not reset between halves, qs advancing 32 B per half.
- **Plausibility:**
  - About 95% of sub-blocks contain -4, consistent with make_q3_quants.
  - `d` is negative and the sub-scales are signed (about 53% negative).
  - Dequantized RMS is 0.009–0.11. The blk.1 outlier has about 10x larger `d` and heavy-tailed sub-blocks, so it is a real layer, not a decode fault.
  - Cross-layer equal-byte fraction is 0.15–0.24, about the chance level Σp²: no near-duplicates.
  - xz ratio is 0.33–0.39.
- **Rights:** pinned README/LICENSE hashes match. Live API metadata: `gated: False`, `cardData.license = apache-2.0`. No credentials in any script. build.sh is local-only.
- **Novelty:**
  - `novelty.py` finds no URL or Q3_K/q3_k_m match locally, in the registry, the ledger or downstream. Tool note: `novelty.py --url https://…` crashes with an "Invalid IPv6 URL" error. This is a tooling bug; the scheme-less URL query works and returns no match.
  - `--type nn_weights` lists the 8-bit code siblings above; no family shares this instrument line.
  - A Q2_K Granite candidate is in the pipeline but not accepted.
- **Breadth:** the driver's Strict v2 output has no redundant series, no sibling clones, no fill warnings and no interleave warnings.
