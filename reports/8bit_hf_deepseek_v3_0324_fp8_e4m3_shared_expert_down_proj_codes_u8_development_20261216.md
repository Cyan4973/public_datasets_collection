# DeepSeek-V3-0324 FP8 E4M3 shared-expert down_proj weight codes uint8 development

## Outcome

Accepted `hf_deepseek_v3_0324_fp8_e4m3_shared_expert_down_proj_codes_u8`. It holds the native OCP FP8 E4M3 (`float8_e4m3fn`) element codes of complete MoE shared-expert down-projection matrices from the official DeepSeek-V3-0324 checkpoint, which was trained natively in FP8 mixed precision. The stored bytes are kept unchanged, one uint8 per weight.

How it differs from existing 8-bit NN-weight families:
- `smollm2_135m_q8_gguf_weights` and downstream `llama_q8_*` / `smollm2_135m_q8_*` hold two's-complement int8 Q8_0 integers.
- `hf_bitnet_b158_2b4t_ternary_weights_i8` holds ternary {-1, 0, +1} values.
- `hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8` holds 16-symbol FP4 codes.
- `hf_redhatai_bge_large_pruned50_quant_onnx_weights_u8` holds affine uint8 codes.
- `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8` holds exponent-only scales.

No 8-bit floating-point weight-code stream exists locally or downstream. This family is a sign-magnitude float code: mirrored sign humps, exponent banding, and one 448 code per 128x128 block. Labelled `new_content_same_modality`.

## Source and rights

- Source: `deepseek-ai/DeepSeek-V3-0324` on Hugging Face, revision `e9b33add76883f293d6bf61f6bd89b497e80e335`, pinned in every URL.
- Access: anonymous. The Hub API reports `gated: false`, `private: false`, `license: mit`.
- License: MIT. The pinned `LICENSE` is 1,064 bytes, sha256 `1c8f573e830ca9b3ebfeb7ace1823146e22b66f99ee223840e7637c9e745e1c7`, and reads "Copyright (c) 2023 DeepSeek".
- Model card: the pinned `README.md` (10,655 bytes, sha256 `598c401e…`) has `license: mit` in its front matter and states "This repository and the model weights are licensed under the MIT License."
- `download.sh` pins the index (8,898,324 B), LICENSE, model card and config by size and sha256, and greps all three license statements.
- Content: model parameters only, no personal data, no credentials.

## Shape and conversion

- Natural record: one layer's complete `model.layers.L.mlp.shared_experts.down_proj.weight`, `F8_E4M3` `[7168, 2048]`, which is 14,680,064 contiguous bytes in its shard.
- Scope: every MoE layer, L = 3..60. `first_k_dense_replace=3` makes layers 0-2 dense. `num_hidden_layers=61`, and layer 61 is the MTP module, which is excluded. `n_shared_experts=1`, so the population is exactly 58 matrices.
- Access: 58 shard headers are range-fetched. Header length N, header sha256, shard size and `data_offsets[0]` are pinned per layer. Each header is checked to be contiguous, to end at the shard size, and to agree with `model.safetensors.index.json`.
- Tensor fetch: bytes `8+N+data_offsets[0] .. +14,680,063`, with HTTP 206 required.
- Conversion: identity. The tensor bytes are written unchanged as a row-major `[output_row, input_feature]` uint8 array.
- Labelling: `numeric_kind = "uint"`, `bit_width = 8`, following the accepted MXFP4 E2M1 codes precedent, because the repository FMT_MAP has no `('float', 8)`. `semantic_meaning` documents the E4M3 bit layout and the dequantization `fp8_value(code) * weight_scale_inv[r//128, c//128]`.
- Not fetched: F32 `weight_scale_inv` block scales, gate_proj/up_proj, routed experts and attention tensors.

## Accepted output

- Primary series: `deepseek_v3_0324_shared_expert_down_proj_fp8_e4m3_codes_u8` (uint8)
- Samples: 58 (layers 3..60)
- Values per sample: 14,680,064 (all equal; median 14,680,064)
- Primary values / bytes: 851,443,712
- Download on disk: 864,648,837 bytes
- Codes per sample:
  - distinct codes: 254 in every sample (min 0, max 254, i.e. all except NaN 0x7F/0xFF)
  - NaN codes: 0
  - zero codes: 206-415
- Distribution per sample:
  - positive share: 0.499742-0.500269
  - modal code: 0x61/0x69/0xE1/0xE9, share 0.019212-0.023933
  - H0: 6.6289-6.8409 bits/code (pooled 6.6791)
- Block structure: 896 of 896 128x128 blocks reach |code| 0x7E (=448) in every sample.
- Duplicates: 58 distinct sha256 values.
- Strict v2: verdict OK.
  - best_bf 1.1948, top op `zl.tokenize_numeric`, gap_pct -0.05.
  - Nearest family is `local:zenodo_offaxis_dhm_holograms_u8`: fdist 0.088, d_bf 0.111, c_top3 0.111, not a clone.
  - The redundant, sibling-clone, fill and interleave lists are all empty.

## Judge checks

- **Gate:** `gate.py` re-run gives PASS with no warnings (values=851,443,712, samples=58, median 14,680,064).
- **Verify:** `bash verify.sh` re-run gives `verify ok: 58 samples, 851443712 bytes` in about 31 s. It re-derives the tensor set from config, index and headers, then:
  - checks each sample is byte-identical to the downloaded tensor;
  - recomputes the histograms with Counter;
  - spot-checks 8 blocks with scalar loops;
  - counts constant rows and rejects duplicates;
  - checks the manifest totals.
- **Local-only build:** `build.sh` calls only the selftest and build steps of `dsv3_fp8.py` on local files. The script contains no network or credential code.
- **Upstream identity:** my own curl range probes (HTTP 206) of layer 31 (first and last 4 KiB of the tensor) and layer 60 (a 4 KiB window 7 MB in) match the sample bytes exactly.
- **Bytes (layers 3, 17, 31, 45, 60):**
  - Exponent-field counts double per bucket toward zero, and the subnormal e=0 count is about equal to the e=1 count (e.g. 3,687 vs 3,966). This is the signature of a genuine E4M3 float code.
  - The exponent field peaks at e=12, and the decoded std is 53-72 on the 448 scale.
  - Lag-1 and row-lag sign agreement are both 0.50, and zlib-6 is about 0.83.
- **Alignment:** 896 of 896 blocks peak at 0x7E, and about 75% contain exactly one such element. A 1-column shift drops this to 884-890/896, and a 64-column or 64-row shift drops it to about 700, so the offsets are exact.
- **Near-duplicates:** cross-layer byte agreement is 0.012-0.0135 (chance level) and sign agreement is 0.50, including layers 10 and 18, which share an in-shard offset.
- **Rights:** I read the pinned LICENSE and the model card License section, and confirmed gated=false and license mit at the pinned sha via the Hub API.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL in another recipe; through a /tmp wrapper the only same-path hit is this staging recipe.
  - `--terms deepseek e4m3 fp8 float8 shared_experts` finds no accepted, registry or downstream family. The only related ledger items are the screened-out Qwen3 FP8 and unsloth DeepSeek-R1 bf16 candidates and the NVFP4 E4M3 block-scales candidate, a different tensor role.
  - `--type nn_weights` lists 11 families, none an FP8 code stream.
- **Volume:** this is the whole natural population of 58, at 851 MB, under the 1 GB cap. One tensor per sample, nothing tiled or concatenated.
- **Cosmetic:**
  - The README `## Status` line still reads "Not yet downloaded or built" and should be updated to the built and verified state.
  - The "What the values look like" section reflects pre-download probes; the full-build numbers above confirm them.
  - Neither point affects the data.
