# IntelLabs SQFT Wanda-60% Mistral-7B-v0.3 v_proj float16 development

## Outcome

Accepted `hf_intellabs_sqft_mistral7b_v03_wanda60_v_proj_f16`. It is built from the official Intel Labs SQFT sparse base model `IntelLabs/sqft-mistral-7b-v0.3-60-base`.

**What the material is.**
- The checkpoint is Mistral-7B-v0.3 pruned one-shot by Wanda to 60% unstructured sparsity.
- Wanda scores each weight by |W_ij| × ||X_j||₂ and prunes within each output row, so exactly int(4096 × 0.6) = 2,457 weights per row are hard zeros.
- Wanda does not update the survivors, so they keep their original Mistral-7B-v0.3 values.
- The recipe collects only the 32 `self_attn.v_proj.weight` matrices, one per decoder layer, as a single shape and scale regime.

**How it differs from existing families.**
- The only 16-bit pruned weight family so far is `hf_redhatai_tinyllama_pruned24_down_proj_f16`. Its SparseGPT 2:4 mask is a period-4 lattice at 50%, and its survivors are OBS-updated.
- This family has an unstructured, activation-aware mask at 60%. Zeros per aligned group of 4 follow Binomial(4, 0.6), and runs fall off geometrically.
- The only other unstructured pruned family is `hf_intel_pruneofa_bert_sparse90_encoder_linear_weights_f32` (90%, float32).
- Strict v2 measured STRONG: best_bf 3.359, production gap +0.05%, top op `zl.divide_by_gcd`. The nearest family is `hf_openhrf_us4us_ring_usct_forearm_rf_i16` at fdist 0.841, and none of the 10 nearest is a clone.
- The modality is known, so this is `new_content_same_modality`.

**Width honesty (the open issue raised by the screener).**
- Every nonzero survivor is exactly representable in bfloat16. In the normal range the low 3 binary16 mantissa bits are always zero, because the dense parent is bf16 and SQFT saved the pruned model as float16.
- This is not counted as widening, for four reasons:
  - The storage format is the publisher's: config `torch_dtype: float16`, all 291 header tensors are F16, and no bf16 release of the pruned model exists.
  - The width is the same (16 → 16), not a hollow upper half: low-byte entropy is about 2.88 bits, high-byte entropy is 2.66–3.14 bits, and each layer has 1,826–2,945 distinct codes.
  - Re-encoding to bf16 would be a local remap.
  - The accepted `hf_uq_gemma4_31b_mmlupro_residual_f16` and `hf_tdig_evo2_7b_hg38_final_norm_hidden_f16` were judged the same way: bf16 content stored as f16 is the publisher's representation, not recipe widening.
- The property is recorded per sample as `nonzero_not_bf16_exact` (0 in all 32).

## Source and rights

- Source: <https://huggingface.co/IntelLabs/sqft-mistral-7b-v0.3-60-base>, revision `b2d0bf095f669ec5adcfdb4ca06a586bf570a289`.
- Shards, with LFS sha256 asserted via the Hub API:
  - `model-00001-of-00003.safetensors`: 4,949,453,696 B, `d4e7f78b…`
  - `model-00002-of-00003.safetensors`: 4,999,819,232 B, `73c04ddf…`
  - `model-00003-of-00003.safetensors`: 4,546,807,712 B, `68971f9d…`
- `model.safetensors.index.json` (sha256 `e489ba55…`, 291 tensors), README.md (`86f4c78d…`) and config.json (`431d52b6…`) are pinned. The header lengths (11,128 / 12,248 / 10,136) and header sha256 values are pinned too.
- License: Apache-2.0.
  - The pinned model card front matter reads `license: apache-2.0`, and the body ends with `## License Apache-2.0`.
  - Hub API: `cardData.license = apache-2.0`, `gated = false`, `private = false`.
  - The base model `mistralai/Mistral-7B-v0.3` is Apache-2.0 and ungated (Hub API probe, 2026-12-22).
- No credentials are used. The payload is trained parameters only, with no personal data.

## Shape and conversion

- Natural record: one complete `model.layers.<L>.self_attn.v_proj.weight` tensor, F16 [1024 out (8 KV heads × 128), 4096 in], row-major.
- Acquisition by byte range only:
  - the u64 header length and JSON header of each shard;
  - then each v_proj span `[8 + N + data_offsets[0], 8 + N + data_offsets[1])`, with the shard taken from `weight_map`.
  - This places layers 0–10 in shard 1, 11–22 in shard 2 and 23–31 in shard 3.
- Each header must describe a contiguous data section ending exactly at the shard size. Each selected tensor must be F16 [1024, 4096].
- The span bytes are written unchanged as the sample: native little-endian IEEE binary16 (`float_format = "ieee754"`).
- Semantic rules shared by download, build and verify: no NaN/Inf; 2,457–2,465 zeros in every row (observed exactly 2,457); at least 1,000 distinct codes; no constant row; |w| ≤ 4; 32 distinct sha256 values.
- Excluded: the q/k/o and gate/up/down projections, embeddings, lm_head, norms, and the 30/40/50% sibling models.

## Accepted output

- Samples: 32 (layers 0–31)
- Primary values: 134,217,728 (4,194,304 per sample)
- Primary bytes: 268,435,456 (8,388,608 per sample)
- Download on disk: 268,510,648 bytes
- Value range: −0.05054..0.04688
- Zero fraction: 0.599854 in every layer, with 2,457 zeros in each of the 32,768 rows
- Negative zeros: 0
- Nonzero values: 53,706,688; of these, 0 are not bf16-exact
- Distinct codes per layer: 1,826–2,945
- Order-0 entropy per layer: 4.66–5.14 bits/value
- binary16 subnormal survivors: only in layers 0–11 (5,575 in L0 down to 4 in L11)
- Aggregate SHA-256 of the samples concatenated in layer order: `7368f2f7e0ddfca7f8c26091b263bcc82192cb92b73f8cef1ca20db01aea73d8`
- Strict v2: STRONG
  - best_bf 3.359, gap +0.05%, mode share 0.5999
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings (median 4,194,304 values, width 16).
- `bash staging/<id>/verify.sh`: succeeded in 24 s with 32 samples, 268,435,456 bytes and 32 distinct sha256 values. build.sh and verify.sh read only local `.data/downloads`, and no script contains a network call outside download.sh or any credential.
- Pinned README, config and index re-hash to the manifest values. All 291 header tensors are F16, and layer 20's data_offsets match the index `source_byte_range`.
- Live cross-check: I range-fetched layer 20, row 517 (8,192 B) from the pinned shard-2 resolve URL. It is byte-identical to the local sample.
- Byte inspection of layers 0, 5, 11, 16, 24 and 31 (stdlib `array`/`struct`):
  - The negative share of nonzero values is 0.4993–0.5009, and median |w| rises with depth from 1.67e-3 to 5.83e-3.
  - The IEEE decode gives plausible weights; a bf16 reading would give nonsense, so `ieee754` is correct in both manifest and index.
  - The normal-range low 3 mantissa bits are zero everywhere (bf16 content).
  - Low/high byte entropy is about 2.88 / 2.66–3.14 bits.
- Mask structure in layers 0, 16 and 31:
  - Zeros per aligned group of 4 match Binomial(4, 0.6), and zero runs fall off geometrically, so the mask is unstructured and not 2:4.
  - All 1,024 rows are distinct.
  - Layer 0 has 1,861 all-zero input columns, from Wanda's activation-norm term.
- Rights: I read the pinned model card and Hub API document myself. A live Hub API probe confirms the pinned sha is current and that both the pruned and the base model are apache-2.0 and ungated.
- Novelty:
  - `novelty.py` was run through a /tmp wrapper because the tool currently crashes on an unrelated recipe URL with a bracketed netloc.
  - `--url` and `--terms sqft wanda sqft-mistral` match only this candidate.
  - The `mistral` term surfaces only the Instruct-model u8 Q6_K o_proj codes recipe, a different source file.
  - `--type nn_weights` lists 15 families, and the instrument line and archive collection have 0 matches.
- Precedent for bf16 content in f16 words: `hf_uq_gemma4_31b_mmlupro_residual_f16` and `hf_tdig_evo2_7b_hg38_final_norm_hidden_f16` (both accepted 2026-10-14).
