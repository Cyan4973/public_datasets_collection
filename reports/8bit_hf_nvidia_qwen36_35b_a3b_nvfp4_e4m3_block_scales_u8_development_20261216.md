# NVIDIA Qwen3.6-35B-A3B NVFP4 FP8 E4M3 block-scale codes uint8 development

## Outcome

`hf_nvidia_qwen36_35b_a3b_nvfp4_e4m3_block_scales_u8` is accepted. Its source is NVIDIA's official ModelOpt NVFP4 checkpoint of `Qwen/Qwen3.6-35B-A3B`.

**How NVFP4 stores the expert weights.**
- Each weight is an FP4 (E2M1) nibble.
- Each run of 16 nibbles along the input dimension shares one FP8 E4M3 scale code, stored as its own typed safetensors tensor `*.weight_scale` (dtype `F8_E4M3`).
- A per-tensor FP32 `weight_scale_2 = amax/(6·448)` sits on top.

**What this recipe collects.** Only the E4M3 scale tensors of the routed-expert `down_proj` matrices, unmodified. The packed FP4 payload is never downloaded.

**How it differs from existing 8-bit families:**
- `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8` holds exponent-only power-of-two scales (UE8M0) per 32 elements, with absolute scale and about 10–20 codes per tensor.
- `hf_deepseek_v3_0324_fp8_e4m3_shared_expert_down_proj_codes_u8` uses the same E4M3 encoding, but for signed weight values, not block scales.

This family holds E4M3 scales with a mantissa, per 16 elements, relative to a per-tensor maximum. The modality (NN quantization scales at 8 bits) is already in the corpus, so the novelty is new content in a known modality. Measured Strict v2 breadth is OK.

## Source and rights

- Source: <https://huggingface.co/nvidia/Qwen3.6-35B-A3B-NVFP4>, pinned to revision `1355db6a052410cfd62085d94b58866fd0f2c3c5` in every URL. It is ungated.
  - Producer: ModelOpt 0.44.0.
  - `hf_quant_config.json` gives `{quant_algo: W4A16_NVFP4, group_size: 16}` for all 40 `mlp.experts` modules, and download.sh asserts this.
- Shards: `model-0000{1,2,3}-of-00003.safetensors`, 10,006,877,608 / 10,003,595,752 / 3,413,864,960 bytes. They are never downloaded whole.
  - Pinned header lengths: 6,937,600 / 8,566,488 / 1,253,352.
  - The JSON header SHA-256 values are pinned in `scripts/nvfp4_scales.py`.
- `model.safetensors.index.json`: 13,726,227 bytes, SHA-256 `d67403a4…`.
- License: Apache-2.0.
  - The pinned model card (9,936 bytes, SHA-256 `1ee59fc4…`) declares `license: apache-2.0` and "ready for commercial/non-commercial use".
  - Its GOVERNING DOWNLOAD TERMS state "Use of the model is governed by the Apache license 2.0", linking the base model LICENSE.
  - That LICENSE, from `Qwen/Qwen3.6-35B-A3B` at pinned revision `345d467b` (11,343 bytes, SHA-256 `50cbab8a…`), is the Apache License, Version 2.0, January 2004.
- No personal data, and no credentials in any script.

## Shape and conversion

Each natural record is one complete tensor `model.language_model.layers.L.mlp.experts.E.down_proj.weight_scale`: dtype `F8_E4M3`, shape `[2048 output rows, 32 blocks]`, where 32 blocks = 512 inputs / 16.

**How each tensor is located and fetched:**
1. The shard header is parsed: an 8-byte LE length, then JSON with dtype, shape and data_offsets.
2. The plan checks that the index and headers agree.
3. It checks that each header's data section is contiguous and ends exactly at the shard size.
4. It checks the full 40×256 population.
5. It requires dtype/shape plus the companions `weight` U8 `[2048,256]` and `weight_scale_2` F32 scalar.
6. Bytes `8+N+off0 .. 8+N+off1-1` are fetched by HTTP range. Every response must be a 206 of exactly 65,536 bytes.

Each tensor is written unchanged in native C order (output_row, input_block). There is no dequantization, remapping or widening, and `weight_scale_2` is neither applied nor emitted. The E4M3 bytes are declared `uint8`, as in the DeepSeek E4M3 precedent. The sign bit is always 0, so code order equals value order.

**Scope.** Experts 0, 8, …, 248 (numeric order) of all 40 layers. That is a coherent stride-8 subset of the 10,240-tensor (671 MB) population.

**Exclusions:**
- gate_proj/up_proj scales (`[512,128]`, a different geometry with many zero blocks);
- shared-expert scales;
- FP8 attention per-tensor scales;
- the scalar scales;
- all weight payloads.

| series | tensor | shape | samples | bytes |
|---|---|---|---|---|
| `qwen36_35b_a3b_expert_down_proj_nvfp4_e4m3_scales_u8` | `down_proj.weight_scale` | [2048, 32] | 1,280 | 83,886,080 |

## Accepted output

- Primary samples: 1,280, each 65,536 values (65,536 bytes); median 65,536.
- Primary values and bytes: 83,886,080.
- Codes: 34..126 (67 distinct). Pooled mode 113 at 0.1084; pooled H0 4.334 bits.
- Per tensor:
  - 23–63 distinct codes;
  - H0 3.45–4.13 bits;
  - minimum code 34–104;
  - every tensor reaches 126 (=448.0) 1–8 times.
- No sign-bit, NaN or zero codes. No duplicate tensors and no duplicate rows within any tensor.
- Mean code per tensor drifts with depth (87–116); layer 0 has the widest low tail.
- Download: 115,087,793 bytes on disk (headers 16.8 MB, index 13.7 MB, tensors 83.9 MB). It took 1,351 s for 1,280 range GETs.
- SHA-256 of the concatenated per-sample SHA-256 hex digests, in index order: `a7d448cc7e80496714a041b9f9b9a3f427281acbdef2bb6bd11455fdb21874b1`.
- Strict v2 (driver):
  - verdict OK; best_bf 2.199 (top op `zl.range_pack`); gap_pct -0.02;
  - nearest family `mast_fuse_fuv_ttag_raw_pha_u8` (fdist 0.208, d_bf 0.127, c_top3 0.127);
  - no redundant series, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings (values=bytes=83,886,080, 1,280 samples, median 65,536).
- **verify.sh:** I re-ran it myself and got `verify ok: 1280 samples, 83886080 bytes … sha256 matched pinned table`.
- **Self-test:** `nvfp4_scales.py selftest` passes.
- **Local-only build:** build.sh and verify.sh only call the local helper on `.data/downloads`.
- **Script ages:**
  - download.sh (10:42) predates the driver download run (17:44–18:06).
  - The helper was edited at 18:10 to make the pinned table mandatory. On a /tmp copy of the download, the current `plan` output is byte-identical to the original `plan.tsv`.
  - Current `validate` passes and regenerates an identical `downloaded_tensors.tsv`.
  - The 1,280 pinned hashes equal the recorded download hashes.
- **Live source check:** a 206 range GET of bytes 801,292,776–801,358,311 of shard 2 at the pinned revision (layer 25, expert 96, offsets from my own header parse) is byte-identical to `layer_25_expert_096.bin`.
- **Bytes:** I inspected six tensors across layers 0–39 with stdlib Python:
  - E4M3 decode gives 0.156..448;
  - distributions are unimodal;
  - lag-1 delta entropy is 3.98–4.71 bits;
  - zlib ratio is 1.77–1.98x.

  I also scanned all 1,280 files for duplicates, near-duplicates (more than 90% bytes equal), duplicate rows and the count of code 126.
- **Rights:** I read the pinned model card's front matter and Terms of Use section, and the base Apache-2.0 LICENSE text.
- **Novelty:**
  - `novelty.py --url huggingface.co/nvidia/Qwen3.6-35B-A3B-NVFP4 --terms nvfp4 e4m3 modelopt weight_scale` finds no URL or downstream match. The term hits are only the DeepSeek FP8 weight-code family (a different quantity) and bitnet. The full `https://` URL form crashed novelty.py with "Invalid IPv6 URL", so I used schemeless queries.
  - `--type nn_quantization_scales` lists the gpt-oss E8M0 (8-bit) and AWQ (16-bit) families. No family shares this instrument line or archive. Hence the label is `new_content_same_modality`, not the scout's `new_quantity`.
- **Caveats recorded:**
  - This is the seventh 8-bit HF neural-network family, after bitnet, DeepSeek FP8, gpt-oss E2M1, gpt-oss E8M0, RedHat ONNX and SmolLM2 Q8. Strict v2 still measures it as distinct.
  - ModelOpt normalization makes the per-tensor maximum code 126 by construction.
  - Rows are correlated through the per-output-row magnitude.
