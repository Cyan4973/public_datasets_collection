# DeepSeek-V3-0324 Native FP8 E4M3 Weight Codes of the MoE Shared-Expert down_proj Matrices (uint8)

DeepSeek-V3 was trained with FP8 mixed precision. The official `deepseek-ai/DeepSeek-V3-0324`
checkpoint stores its linear-layer weights natively as one-byte OCP FP8 **E4M3**
(`float8_e4m3fn`) values, tensor dtype `F8_E4M3`. Each 128×128 block shares one F32 inverse
scale (`weight_scale_inv`). This recipe collects the **FP8 codes** of the single shared-expert
down-projection matrix in every MoE layer. The bytes are kept unchanged, one `uint8` per weight.
The codes are not dequantized and the block scales are not collected.

## Material

| series | source tensor | per sample | samples | bytes |
|---|---|---|---|---|
| `deepseek_v3_0324_shared_expert_down_proj_fp8_e4m3_codes_u8` | `model.layers.L.mlp.shared_experts.down_proj.weight`, `F8_E4M3` `[7168, 2048]` | `[7168 output rows, 2048 input features]` = 14,680,064 codes | 58 | 851,443,712 |

- Scope: all MoE layers, L = 3..60. In `config.json`, `first_k_dense_replace = 3` makes
  layers 0-2 dense, and `num_hidden_layers = 61` gives layers 0..60. The index also lists a
  `model.layers.61.*` set, which is the multi-token-prediction module
  (`num_nextn_predict_layers = 1`). It is excluded because it is not part of the main stack.
  Each layer has exactly one shared expert (`n_shared_experts = 1`), so the whole natural
  population is 58 matrices. That is 851 MB, under the 1 GB cap, so no subsampling is needed.
  The scout card proposed 20 layers; this recipe takes all 58.
- One natural record is one layer's complete shared-expert down_proj matrix. It is stored
  contiguously in its shard, and nothing is tiled or concatenated.
- Only one projection type is collected. `gate_proj`/`up_proj` are sibling projections with
  the same format. The 256 routed experts per layer, the attention weights and the F32
  `weight_scale_inv` tensors are never fetched. Pooling down_proj across layers keeps one
  regime: same format, shape and block scheme, and one training run.

## Code layout (E4M3, OCP `float8_e4m3fn`)

- bit 7 is the sign, bits 3-6 the biased exponent `e` (bias 7), and bits 0-2 the mantissa `m`.
- `e > 0`: value = (−1)^s · 2^(e−7) · (1 + m/8). `e = 0`: subnormal, (−1)^s · 2^−6 · m/8.
- `0x7F` and `0xFF` are NaN. There are no infinities. The largest finite magnitude is 448
  (`0x7E`/`0xFE`). `0x00` and `0x80` are ±0.
- Dequantized weight = `fp8_value(code) · weight_scale_inv[row // 128, col // 128]`. The reference
  is `deepseek-ai/DeepSeek-V3` @ `9b4e9788e4a3a731f7567338ed15d3ec549ce03b`,
  `inference/kernel.py` L83-85 (`x = load(...).to(float32)`, `s = load(s_ptr + pid_m*n + pid_n)`,
  `y = x * s`). The same file's quantizer (L28) uses `s = amax / 448`, so in every 128×128
  block the largest magnitude maps to code `0x7E`. The recipe uses that property as an
  alignment check.
- `numeric_kind = "uint"`, `bit_width = 8`, following the accepted
  `hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8` (FP4 E2M1 codes stored as uint8). The
  repository format map has no 8-bit float kind. The bytes are the checkpoint's own storage
  bytes and are not reinterpreted.

## What the values look like (probe, before download)

Six 2 MiB windows were read: the first and last 1024 rows of layers 3, 31 and 60.

- 254 distinct codes, i.e. every code except the two NaNs. No NaN codes, and only 36-56 zeros
  per window.
- Positive share 0.4998-0.5002. Sign-mirror L1 (Σ|c[m] − c[m|0x80]| / n) is at most 0.005.
  The histogram is two mirrored humps. The exponent field peaks at e = 12-13, i.e. magnitudes
  32-64 on the 448-normalized scale, and has a long tail down to e = 0 (subnormals).
- The largest single-code share is 0.019-0.024, and H0 is 6.61-6.87 bits/code.
- zlib-9 ratio 0.83-0.85 (≈1.19×). No constant rows.
- **Every** 128×128 block in the windows (128 of 128 in each window) has max magnitude code
  `0x7E` = 448. This confirms the block-scaled quantizer and the byte alignment of the range
  offsets.

## Provenance and license

- Repository: <https://huggingface.co/deepseek-ai/DeepSeek-V3-0324>, revision
  `e9b33add76883f293d6bf61f6bd89b497e80e335` (lastModified 2025-03-27), pinned in every URL.
  It is ungated: Hub API `gated: false`, `cardData.license: mit`.
- `LICENSE` (1,064 bytes, sha256 `1c8f573e…`) is the MIT License, "Copyright (c) 2023 DeepSeek".
- The model card `README.md` (10,655 bytes) says: "This repository and the model weights are
  licensed under the [MIT License](LICENSE)." Its front matter has `license: mit`.
  `download.sh` greps all three statements.
- Citation: DeepSeek-AI, *DeepSeek-V3 Technical Report*, arXiv:2412.19437.

## Access path

1. Fetch `model.safetensors.index.json` (8.9 MB), `LICENSE`, `README.md` and `config.json`.
   Each is pinned by size and sha256.
2. For each of the 58 shards that hold a selected tensor, range-GET the 8-byte prefix
   (little-endian u64 `N`) and then the `N`-byte JSON header. The header length, header
   sha256, shard size and tensor start offset are pinned in `scripts/dsv3_fp8.py`
   (`LAYERS`).
3. `dsv3_fp8.py plan` runs these checks:
   - the config says fp8 / e4m3 / [128,128] blocks and gives the expected layer range;
   - the index lists shared-expert down_proj for 3..61, and 3..60 is kept;
   - each pinned shard is the one the index names;
   - header and index tensor sets agree;
   - the data section is contiguous and ends at the shard size;
   - dtype is `F8_E4M3`, shape `[7168, 2048]`, length 14,680,064, start offset as pinned;
   - the companion scales are `F32 [56, 16]`.
4. For each tensor, range-GET exactly `8+N+data_offsets[0] .. 8+N+data_offsets[1]−1`. The
   `resolve/` URL redirects to the HF Xet CAS bridge, which honours Range. A response must be
   HTTP 206. A 200 (whole shard, ≥ 4.3 GB) is refused by `--max-filesize`. Interrupted ranges
   resume by appending to `.part`. There is no `--max-time`; the stall limit is
   `--speed-limit 1024 --speed-time 120`.
5. Semantic check per tensor. Each of these is fatal:
   - NaN codes above 1e-6 of the values;
   - fewer than 200 distinct codes;
   - modal share above 0.08;
   - positive share outside [0.47, 0.53];
   - sign-mirror L1 above 0.05;
   - fewer than 12 exponent fields used;
   - more than 1% constant rows;
   - fewer than 95% of the 896 blocks reaching |448|.

   `validate` then writes `downloaded_tensors.tsv` with the per-tensor sha256.

Expected download: 851,443,712 tensor bytes + 4,264,313 header bytes + 8,911,703 metadata
bytes = **864,619,728 bytes**.

## Build and verify

- `build.sh` first runs the self-test:
  - E4M3 spot values (1.0, ±448, 16, 32, 240, subnormals, NaN);
  - parsing and slicing a synthetic safetensors file with an `F8_E4M3` tensor;
  - the full checks on a synthetic block-scaled tensor;
  - rejection of corrupted variants: all zeros, a NaN-filled prefix, one-sided signs, and
    codes shifted so that no block reaches 448.

  It then re-runs the plan checks, compares each tensor with its recorded sha256, re-applies
  the semantic checks, and writes:
  - `samples/<id>/deepseek_v3_0324_shared_expert_down_proj_fp8_e4m3_codes_u8/layer_LL.bin`;
  - `index/<id>/samples.jsonl`, with per-sample `nan_count`, `zero_count`, `distinct_codes`,
    `modal_share`, `positive_share`, `blocks_at_448` and `h0_bits`;
  - `filtered/<id>/ingest_stats.json`, with full 256-bin histograms.
- `verify.sh` re-derives the tensor set from config, index and headers with its own parsing.
  It then:
  - requires each sample to be byte-identical to the downloaded tensor;
  - recomputes the histogram statistics with `collections.Counter` (build uses `bytes.count`);
  - spot-checks 8 fixed blocks with scalar loops;
  - counts constant rows;
  - rejects duplicates;
  - checks the manifest `sample_count` / `total_size_bytes`.
- Before download, a dry run on a synthetic DATA_DIR in /tmp completed `validate`, `build` and
  `verify`. It used the real pinned headers and 58 synthetic tensors: 58 samples,
  851,443,712 bytes, about 35 s build and 30 s verify.

## Novelty and caveats

- The scout's `novelty.py` search with terms deepseek, e4m3 and fp8 found no recipe, registry
  entry or downstream family. The only related ledger item is the screened-out
  `hf_qwen3_0p6b_fp8_e4m3_linear_weights_f8` (needs_tooling: no 8-bit float kind). This recipe
  resolves that blocker the same way the accepted MXFP4 codes recipe does.
- Existing 8-bit NN-weight families:
  - BitNet ternary i8;
  - SmolLM2 Q8_0 GGUF int8;
  - gpt-oss MXFP4 E2M1 codes, 16 symbols;
  - gpt-oss E8M0 block scales.

  None is an 8-bit floating-point code stream. This is a new quantity in a known modality (NN
  checkpoint tensors), not a new modality.
- Strict v2 risk is moderate. The bytes are close to i.i.d. within a tensor, and the zlib ratio
  is only about 1.19×. The rejected Whisper QUInt8 family failed as "bell-shaped near-noise
  bytes" against `csiro_parkes_uwl_search_mode_u8`. The E4M3 byte distribution has a different
  structure:
  - two mirrored humps separated by 128 (sign bit);
  - an 8-wide mantissa plateau inside each exponent bucket;
  - a 448 code in every 128×128 block.

  It may still land near other noise-like u8 families. If the gate returns WEAK, that is the
  honest outcome. The family is not padded with other projection types, and the bytes are not
  re-encoded to dodge the gate.
- The block scales (F32) are a different quantity and width and are not collected. Without
  them the codes give relative magnitudes within a block only.

## Status

Authored 2026-12-16. Not yet downloaded or built.
