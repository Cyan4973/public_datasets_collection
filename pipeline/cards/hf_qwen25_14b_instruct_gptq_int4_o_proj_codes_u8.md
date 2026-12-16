# Qwen2.5-14B-Instruct-GPTQ-Int4 (official Qwen, Apache-2.0): Native GPTQ 4-bit Symmetric Integer Weight Codes (group_size 128, sym, desc_act off) of the Attention o_proj Matrices (5120x5120), Unpacked from the 8-per-Int32 qweight Tensors, One Layer Matrix per Sample (every 3rd of 48 layers), UInt8

- Candidate id: `hf_qwen25_14b_instruct_gptq_int4_o_proj_codes_u8`
- Width: uint8
- Quantity: Per-weight GPTQ integer code q in 0..15 (dequantized w = scale_group * (q - 8) for symmetric GPTQ). Uniform grid with a per-128-group max-abs scale, so the codes form a bell centred on 8.
- Source: https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4
- Resources: https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4/resolve/main/model.safetensors.index.json, https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4/resolve/main/model-00001-of-00003.safetensors, https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4/resolve/main/model-00002-of-00003.safetensors, https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4/resolve/main/model-00003-of-00003.safetensors, https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4/resolve/main/config.json
- License: Apache-2.0
- License evidence: https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4/blob/main/LICENSE
- License quote: Model card: 'license: apache-2.0 / license_link: https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4/blob/main/LICENSE'; LICENSE file: 'Apache License Version 2.0, January 2004'
- Natural record: One complete model.layers.N.self_attn.o_proj.qweight tensor (I32 [640,5120] = 26,214,400 int4 codes), N = 0,3,6,...,45 (16 layers). All 48 layers would be 1.26 GB, over the cap.
- Estimated samples: 16
- Estimated primary values: 419,430,400
- Estimated download bytes: 210,000,000
- Estimated primary bytes: 419,430,400
- Decode path: download.sh fetches model.safetensors.index.json (o_proj.qweight lives in shard 1 for 17 layers, shard 2 for 28 and shard 3 for 3). For each needed shard it reads the 8-byte header length and the JSON header, then makes one HTTP Range GET per selected o_proj.qweight (13,107,200 bytes). Pin commit sha 08fdbde5eea15cd2aae884125fbfd604dec19818, sizes and offsets, and check config quantization_config (bits 4, group_size 128, sym true, desc_act false). build.sh (pure stdlib) uses struct '<I' per int32 word. Nibble i (i=0..7, low first) is the code for input row 8*r+i, giving the logical [in_features=5120, out_features=5120] code matrix. Emit it row-major as uint8 (or transpose to [out,in]; state the order in the manifest).
- Novelty kind: new_quantity
- Measurement type: nn_weights
- Instrument line: GPTQ (AutoGPTQ/Optimum) symmetric int4 group-128 quantizer
- Archive collection: Hugging Face Hub (Qwen official)
- Novelty evidence: No GPTQ or Qwen2.5-14B material in the registry or ledger (grep 'gptq|qwen25_14b' returns nothing). The only Qwen2.5 recipe is hf_qwen25_7b_instruct_awq_group_scales_f16 (different model, different file, f16 scales). Existing 8-bit weight-code families: Q8_0 (h0 ~7.65), BitNet ternary (~1.55), MXFP4 E2M1 (pipeline; sign-magnitude codes, bimodal in code space) and FP8 E4M3. A uniform-grid symmetric int4 bell centred on 8 is not represented. In the zlsim library, the nearest iid entropy neighbour is census_pums_usual_hours_worked_u8 (h0 3.58, h1 3.55, card_frac 0.38, much wider value range).
- Homogeneity: One tensor role (o_proj) from one model and one quantizer configuration (GPTQ int4, sym, group 128, no act-order), all 5120x5120. scales (f16), qzeros (constant) and g_idx (trivial) are excluded, as are the other projections.
- Risks: (1) Entropy is close to PUMS hours worked (3.47 vs 3.58 bits, ~3% in order-0 terms), so the Strict v2 d_bf test could pass; separation would have to come from the fdist features (16-value alphabet vs ~99, unimodal bell). (2) Possible closeness to the MXFP4 E2M1 code family once accepted, though the code-space shape and delta statistics differ (sign flips 0<->8 in E2M1). (3) Sibling concern with the NF4 candidate in the same batch (h0 3.88, flat): different quantizer and distribution, ~11% apart. (4) Hugging Face rate limiting (429 seen once): 16 large range requests with retries.
- Probe evidence: Range GET bytes 0-0 on model-00002-of-00003.safetensors returned 206. config.json quantization_config: quant_method gptq, bits 4, group_size 128, sym true, desc_act false. Header of shard 1 shows layers.5.self_attn.o_proj.qweight I32 [640,5120], qzeros I32 [40,640], scales F16 [40,5120], g_idx I32 [5120]. Index metadata total_size 9,988,581,376; last layer index 47. I downloaded 1 MB of layers.5 o_proj.qweight (2,000,000 codes): H0 3.465, H1-conditional 3.465, xz 0.4596, histogram bell peaked at 8 (305,537) with tails at 0 (4,364) and 15 (19,066).

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_132315_384470.jsonl`).
