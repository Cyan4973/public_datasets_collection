# Qwen2.5-7B-Instruct-AWQ per-group scale float16 development

## Outcome

Accepted `hf_qwen25_7b_instruct_awq_group_scales_f16` from the official Qwen AWQ checkpoint of Qwen2.5-7B-Instruct.

**How the checkpoint stores its weights.**
- Every linear module of the 28 transformer layers is quantized with AWQ: GEMM layout, 4 bits, group_size 128, with zero points.
- Each module stores packed int32 `qweight` [in, out/8] and `qzeros` [in/128, out/8].
- It also stores an F16 `scales` tensor [in/128, out]: one dequantization multiplier per group of 128 input weights per output channel, so w = (q − z) · scale.

**What this recipe collects.** All 196 `.scales` tensors, verbatim, one sample per tensor. The packed weights are never downloaded.

**How it differs from existing families:**
- The only other quantization-scale family is `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8`, which holds 8-bit UE8M0 power-of-two exponents.
- The local 16-bit NN families hold zero-centred weights (`hf_smolllm2_135m_safetensors_f16`, bf16) or activations (`hf_qwenmath_qwen25_7b_lastlayer_hidden_bf16` and others).
- These scales are strictly positive, continuous, log-normal-like f16 values in a narrow exponent band.

The modality (NN checkpoint tensors) is known. This is the first 16-bit continuous quantization-scale family (`new_content_same_modality`). The zlsim breadth measured OK.

## Source and rights

- Source: <https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-AWQ>, pinned to revision `b25037543e9394b818fdfca67ab2a00ecc7dd641` (lastModified 2024-10-09). The pin appears in every URL.
- The Hub API reports `gated: false`, `private: false`, `base_model: Qwen/Qwen2.5-7B-Instruct`.
- Shards:
  - `model-00001-of-00002.safetensors`: 3,996,422,976 B, header length 70,456.
  - `model-00002-of-00002.safetensors`: 1,574,406,784 B, header length 11,896.
  - The JSON header SHA-256 values are pinned in `scripts/awq_scales.py`.
- `model.safetensors.index.json`: 62,662 B, SHA-256 `559b6859…`, 731 tensors.
- License: Apache-2.0.
  - The pinned `LICENSE` (11,343 B, SHA-256 `832dd9e0…`) is the Apache License, Version 2.0, January 2004.
  - The pinned model card front matter declares `license: apache-2.0`, with `license_link` pointing to that LICENSE.
  - The license covers the released checkpoint files, which contain the scale tensors.

## Shape and conversion

Each natural record is one complete `model.layers.L.<module>.scales` tensor.

**How each tensor is located and fetched:**
1. `download.sh` range-GETs the 8-byte LE length and the JSON header of each shard.
2. `awq_scales.py plan` checks:
   - that the index and the headers agree;
   - that each data section is contiguous and ends exactly at the shard size;
   - that there are exactly 196 F16 `.scales` tensors (168 + 28), one per layer × module;
   - each tensor's shape and its byte length of prod(shape)·2;
   - the companion qweight/qzeros I32 shapes, which confirm the [in/128, out] axis reading.
3. Each tensor is fetched by HTTP range from the `resolve/` URL. Every response must be 206, and a 200 (full shard) response is refused.
4. Each tensor is checked semantically: strictly positive finite binary16, at least 256 distinct values, modal share at most 0.10, no constant row.

**What the build writes.** `build.sh` writes each tensor unchanged as little-endian IEEE binary16 in C order (input_group, output_channel). It records the shape, layer, module, source byte range, SHA-256, and min/max from the stored f16.

**What is never fetched:** qweight/qzeros, biases, and the unquantized embed/norm/lm_head weights.

| module | shape | values | tensors |
|---|---|---|---|
| mlp.down_proj | [148, 3584] | 530,432 | 28 |
| mlp.gate_proj / up_proj | [28, 18944] | 530,432 | 28 + 28 |
| self_attn.q_proj / o_proj | [28, 3584] | 100,352 | 28 + 28 |
| self_attn.k_proj / v_proj | [28, 512] | 14,336 | 28 + 28 |

## Accepted output

- Primary series: `qwen25_7b_instruct_awq_group_scales_f16` (float, 16-bit, `float_format = "ieee754"`, little-endian)
- Primary samples: 196 (168 from shard 1, layers 0–23; 28 from shard 2, layers 24–27)
- Primary values: 50,978,816
- Primary bytes: 101,957,632
- Sample size: minimum 14,336 values, median 100,352, maximum 530,432
- Value range: 5.144e-5 .. 2.3125. All values are strictly positive and finite.
  - The extremes are layer-1 outliers: q_proj up to 2.31, k_proj up to 0.56.
  - Per-tensor medians run 2.1e-3 .. 7.5e-2.
- Subnormals: 14 distinct patterns, only in layer 1 gate_proj and up_proj.
- Per tensor: 1,312 – 8,599 distinct values, modal share 0.0011 – 0.0061, order-0 entropy 9.58 – 12.01 bits/value, no constant rows.
- Download on disk: 102,189,898 B, about 1.8% of the 5.57 GB checkpoint.
- Aggregate SHA-256 of the samples, concatenated in index order: `848ed179a1bbc00977196ea3dc09ab91c8bf30855e712fa730b9995f3bad3214`
- zlsim breadth: OK.
  - Nearest is `ign_lidarhd_intensity_u16`: distance 0.0573, loss 0.0058.
  - Next is `sarscov2_tem_projection_i16`: distance 0.061, loss 0.064 (downstream) and 0.012 (local).

## Judge checks

- `gate.py` passed: 196 samples, 50,978,816 values, 101,957,632 bytes, median 100,352, width 16, no warnings.
- I re-ran `verify.sh`: it passed in 13 s.
  - It re-derives the tensor set from the index and headers and compares every sample byte for byte with its range.
  - It decodes the f16 bit patterns by hand and checks min/max exactly against the index.
  - It re-checks degeneracy and the manifest counts.
- The recipe scripts were last modified at 06:24, before the 06:27 driver download. `build.sh` reads only `.data/downloads`, and there is no network code outside `download.sh`.
- Bytes, inspected with stdlib `struct`:
  - The header dtypes are scales F16 and qweight/qzeros I32.
  - High bytes across all samples run 0x03..0x40, with mode 0x1c, which is about 2^-8 under IEEE binary16. A bfloat16 reading would give about 1e-21, so `ieee754` is correct in the manifest and in all 196 index rows.
  - Per-module log10 standard deviation is 0.07..0.64.
  - Same-shape tensors in adjacent layers, and the gate/up and k/v sibling pairs, agree positionally on at most 0.21% of values, so no sample is a near-duplicate.
  - No fill: the maximum modal share is 0.0061.
- Remote spot-check: a fresh 4 KB range GET (HTTP 206) of `model.layers.25.self_attn.v_proj.scales` from shard 2 matches the local sample byte for byte.
- Rights:
  - I re-hashed the local LICENSE (Apache-2.0 text, 202 lines) and the model card (`license: apache-2.0`).
  - The Hub API at the pinned revision reports `gated: False`.
  - The scripts contain no credentials.
- Novelty:
  - `novelty.py --url … --terms awq Qwen2.5-7B-Instruct-AWQ gptq quantization_scales qzeros Qwen2.5` finds no downstream match, and no recipe, registry or ledger match beyond this candidate and the unrelated Qwen-math activation family.
  - `--type nn_quantization_scales` finds only the 8-bit gpt-oss E8M0 family.
  - The instrument line and archive have no matches.
- Breadth caveat: the verdict is OK, but it is marginal. `ign_lidarhd_intensity_u16`'s trained compressor is within 3% on this material (loss 0.58%), and the family passes only because the feature distance (0.057) is just above the 0.05 threshold.
- Cosmetic: the README's Status line ("Awaiting the driver's download run") is stale. The realized statistics elsewhere in the README and manifest are correct.
