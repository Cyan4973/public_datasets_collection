# RedHatAI Mistral-7B-Instruct-v0.3-quantized.w8a8 (compressed-tensors, Apache-2.0): Native Int8 Per-Output-Channel Symmetric GPTQ Weight Codes of the Attention o_proj Matrices (4096x4096, minmax channel scale), One Layer Matrix per Sample (all 32 layers), Int8

- Candidate id: `hf_redhatai_mistral7b_v03_w8a8_int8_o_proj_codes_i8`
- Width: int8
- Quantity: Signed 8-bit integer weight codes q in [-128,127] of the self_attn.o_proj Linear weights, quantized by GPTQ with one symmetric scale per output row (weight = q * weight_scale[row]). The scales are not collected.
- Source: https://huggingface.co/RedHatAI/Mistral-7B-Instruct-v0.3-quantized.w8a8
- Resources: https://huggingface.co/RedHatAI/Mistral-7B-Instruct-v0.3-quantized.w8a8/resolve/main/model-00001-of-00002.safetensors, https://huggingface.co/RedHatAI/Mistral-7B-Instruct-v0.3-quantized.w8a8/resolve/main/model-00002-of-00002.safetensors, https://huggingface.co/RedHatAI/Mistral-7B-Instruct-v0.3-quantized.w8a8/resolve/main/model.safetensors.index.json, https://huggingface.co/RedHatAI/Mistral-7B-Instruct-v0.3-quantized.w8a8/resolve/main/config.json, https://huggingface.co/RedHatAI/Mistral-7B-Instruct-v0.3-quantized.w8a8/resolve/main/recipe.yaml
- License: Apache-2.0
- License evidence: https://huggingface.co/RedHatAI/Mistral-7B-Instruct-v0.3-quantized.w8a8/raw/main/README.md
- License quote: license: apache-2.0 (model card front matter; Hub tag license:apache-2.0; base model mistralai/Mistral-7B-Instruct-v0.3 is also Apache-2.0)
- Natural record: One complete quantized weight tensor model.layers.N.self_attn.o_proj.weight (I8, shape [4096,4096], row-major [out,in]) per sample, for all 32 decoder layers.
- Estimated samples: 32
- Estimated primary values: 536,870,912
- Estimated download bytes: 537,000,000
- Estimated primary bytes: 536,870,912
- Decode path: curl reads the 8-byte safetensors header length and JSON header of each shard with range GETs. model.safetensors.index.json maps each layer's o_proj to its shard. The script then byte-range fetches only the [data_offsets] span of each I8 o_proj tensor (16,777,216 bytes each). Python writes the raw int8 bytes verbatim, since the dtype I8 is already little-endian int8. Verify: dtype=='I8', shape==[4096,4096], and length matches the offsets. Pin revision bc5436553519b5cff84c49ca162438d9390a6ce9 and the shard LFS sha256s (fd3b98cd..., 7752bfca...).
- Novelty kind: new_quantity
- Measurement type: nn_weights
- Instrument line: llm-compressor GPTQ W8A8 int8 per-channel symmetric weight quantization (compressed-tensors int-quantized format), Mistral-7B-Instruct-v0.3
- Archive collection: huggingface.co/redhatai
- Novelty evidence: novelty.py (run through a /tmp wrapper because the stock script raises ValueError on a malformed recipe URL) finds no term, registry or ledger matches for w8a8 or compressed-tensors; the URL matches only on the huggingface.co host. Existing 8-bit weight-code families: Q8_0 GGUF blocks (smollm2/llama_q8: per-32 absmax, near-flat 7+ bit codes), bitnet ternary, GPTQ int4 (16 symbols), Q6_K (64 symbols), E2M1 FP4, DeepSeek FP8 E4M3, NVFP4 scales, and the bge pruned uint8 zp-128 ONNX (about 50% exact zero point). A per-output-channel symmetric int8 code, with the scale set by the row maximum over 4096 inputs, is a different regime: peaked heavy-tailed codes using all 256 symbols. Probe: H0 6.50 bits, zlib 0.82, xz 0.81. That sits well apart from Q8_0's near-uniform block codes and Q6_K's 64-symbol alphabet.
- Homogeneity: One tensor role (attention o_proj), one quantizer (GPTQ, symmetric, per channel, 8-bit, dampening 0.01), one checkpoint, identical shape in every layer. One scalar code per weight, nothing interleaved. Scales are excluded, and no sibling projections are bundled.
- Risks: Near-iid int8 codes could land within Strict v2 distance of an existing near-Gaussian int8 stream: alphaearth_embedding_axis_i8, sharad_edr_ss19_echo_i8, or the llama_q8_* families if those store pure codes. Mistral-7B-v0.3 is also the base model of the accepted Q6_K recipe; that is a different quantizer and file, but the judge may weigh it. Output is 537 MB; it can be cut to 16 evenly spaced layers (268 MB) if the judge prefers.
- Probe evidence: API: license apache-2.0, not gated, sha bc5436553519. config.json quantization_config: format int-quantized, weights num_bits 8, strategy channel, symmetric true, ignore lm_head. recipe.yaml: GPTQModifier. Shard-1 header parsed by range GET: model.layers.0.self_attn.o_proj.weight I8 [4096,4096] at offsets [450990080,467767296], plus weight_scale BF16 [4096,1]. A 2 MiB range of layer-0 o_proj: all 256 values present, most common 0/-1/1/-2, H0 6.499, zlib 0.821, xz 0.813.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261219_235903_582486.jsonl`).
