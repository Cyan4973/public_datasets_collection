# Qwen2.5-14B-Instruct GPTQ int4 o_proj weight codes uint8 development

## Outcome

Accepted `hf_qwen25_14b_instruct_gptq_int4_o_proj_codes_u8` from the official Qwen release `Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4`, pinned to revision `08fdbde5eea15cd2aae884125fbfd604dec19818`.

It is the corpus's first GPTQ material: uniform-grid, offset-binary 4-bit integer weight codes with one max-abs scale per 128-input group per output channel.

It differs from the nearest accepted families:
- `hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8` holds sign-magnitude FP4 codes with a mirrored comb histogram. GPTQ codes form a single bell centred on 8.
- `hf_qwen25_7b_instruct_awq_group_scales_f16` holds the f16 scales of a different model at a different width.

Strict v2 measured the family as OK.

## Source and rights

- Source: Hugging Face model repository `Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4` at revision `08fdbde5` (lastModified 2024-10-09). It is ungated (Hub API `gated: false`).
- Shards: `model-0000{1,2,3}-of-00003.safetensors`, 3,994,593,192 / 3,970,552,224 / 2,023,614,088 bytes. Only byte ranges are fetched.
- Pinned evidence: `model.safetensors.index.json`, `LICENSE`, `README.md` and `config.json` are each pinned by size and sha256. The three safetensors header lengths and JSON header sha256 values are also pinned.
- License: Apache-2.0.
  - The `LICENSE` file is the Apache License, Version 2.0, January 2004, sha256 `832dd9e0…`, identical to the accepted Qwen2.5-7B-AWQ recipe's LICENSE.
  - The model card front matter reads `license: apache-2.0`, with `license_link` pointing to that file.

## Shape and conversion

- **Quantizer configuration.** `config.json` `quantization_config` is asserted to be gptq, bits 4, group_size 128, sym true and desc_act false.
- **Natural record.** One sample is one complete `model.layers.L.self_attn.o_proj.qweight` tensor, I32 `[640, 5120]`, for L = 0, 2, …, 46. All 48 layers would be 1.26 GB, over the cap.
- **Unpacking.**
  - Nibble `i` (low first) of the little-endian word `[r, c]` is the code for input feature `8r+i` and output channel `c`.
  - Codes are written as a row-major `[out=5120, in=5120]` uint8 matrix, the `nn.Linear` orientation.
  - There is no remapping and no dequantization.
- **Companion tensors (validation only).** In every selected layer, `qzeros` is the constant `0x77777777` (legacy AutoGPTQ storage, effective zero 8) and `g_idx == k // 128`.
- **Excluded.** F16 scales, the other projections, biases and unquantized tensors are never requested.

## Accepted output

- Primary samples: 24, each 26,214,400 values. Minimum, median and maximum sample size are all 26,214,400.
- Primary values and bytes: 629,145,600.
- Download: 317,521,920 tensor bytes (72 tensors) plus about 330 KB of metadata and headers.
- Aggregate histogram, codes 0..15:
  `[1322302, 4790656, 8061407, 16285411, 29756332, 48604821, 70068104, 88008088, 95203505, 88024584, 70085288, 48639034, 29781661, 16306375, 8074162, 6133870]`
- Aggregate H0: 3.471 bits.
  - Per-layer H0 runs from 3.415 (layer 0) to 3.477.
  - The mode is always 8, with share 0.150–0.166.
  - Code 15 has about 4.6x the count of code 0 (positive-tail clamp).
- Strict v2, verdict OK:
  - best_bf 2.299, top operation `zl.tokenize_numeric`, production gap -0.01%.
  - Nearest family: local NVFP4 E4M3 block scales at fdist 0.1713 (d_bf 0.044, c_top3 0.045). It is not a clone, because fdist ≥ 0.15.
  - The E2M1 codes family is at fdist 0.258, d_bf 0.107.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings.
- `bash staging/<id>/verify.sh`: run by me, exit 0 in 47 s. It confirms that every sample is byte-identical to an independent struct `'<I'`-and-shift re-unpack of its source tensor. It also checks the companions, hashes, statistics and manifest totals.
- `build.sh` and `gptq_codes.py` use only the standard library and have no network imports. Build reads only `.data/downloads`.
- Bytes, inspected with stdlib scripts under `/tmp/autocollect/<id>/` on layers 0, 10, 24 and 46:
  - Histograms and H0 match the index.
  - H1 ≈ H0: near-iid symbols with mild per-row and per-column structure. The per-row share of code 8 runs from 0.129 to 0.279.
  - xz on the first 4 MB gives about 0.46–0.47.
- GPTQ structure test:
  - 100% of aligned (output row, 128-input group) blocks contain a code with |q-8| ≥ 7, as max-abs group scaling requires.
  - Windows shifted by +64 fall below 7 in about 7–20% of cases, and output-axis windows in about 22–34%.
  - This confirms the nibble order, the orientation and the group alignment.
- Inter-layer code equality is at chance level (L2/L4 0.1051 vs 0.1050; L0/L46 0.1076 vs 0.1079), so there are no duplicate layers.
- Rights:
  - I read the downloaded LICENSE and the model card front matter.
  - A Hub API probe at the pinned sha returned gated=False, private=False, cardData.license=apache-2.0.
  - No credentials appear in any script.
- Novelty:
  - `novelty.py`, through a /tmp wrapper because the stock script crashes on a malformed URL in another recipe, found no GPTQ, qweight or int4 family locally, in staging, in the registry, in the ledger or downstream.
  - `--type nn_weights` lists the existing quantized-weight families (E2M1, BitNet, Q8_0, FP8, ONNX uint8).
  - It is labelled `new_content_same_modality`, not a new modality.
