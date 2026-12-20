# Microsoft phi-4 Official GGUF (microsoft/phi-4-gguf, MIT) Q5_K File: Native llama.cpp Q5_K 5-bit Asymmetric K-Quant Weight Codes (0-31, 256-weight super-blocks, 8 sub-blocks of 32 with 6-bit scale and min) of the Attention attn_output Matrices (5120x5120), Unpacked from the qs/qh Bit Planes, One Layer Matrix per Sample (layers 0,2,...,38 of 40), UInt8

- Candidate id: `hf_microsoft_phi4_gguf_q5k_attn_output_codes_u8`
- Width: uint8
- Quantity: Q5_K weight code q = low nibble of qs + 16 * qh bit (0..31). Dequantized weight = d*sc_j*q - dmin*m_j. Only the integer codes are emitted; d, dmin, the scales and the mins are not.
- Source: https://huggingface.co/microsoft/phi-4-gguf
- Resources: https://huggingface.co/microsoft/phi-4-gguf/resolve/6edc2ef6664b739a8e11e62f2672ff6afe0c15ac/phi-4-Q5_K.gguf, https://huggingface.co/microsoft/phi-4-gguf/resolve/6edc2ef6664b739a8e11e62f2672ff6afe0c15ac/LICENSE
- License: MIT
- License evidence: https://huggingface.co/microsoft/phi-4-gguf/resolve/main/LICENSE
- License quote: Copyright (c) Microsoft Corporation. MIT License. Permission is hereby granted, free of charge, to any person obtaining a copy ... (HF card license: mit; the GGUF metadata itself says general.license = mit)
- Natural record: One complete blk.N.attn_output.weight tensor (5120x5120 = 26,214,400 codes, in [out,in] row order as stored)
- Estimated samples: 20
- Estimated primary values: 524,288,000
- Estimated download bytes: 360,448,000
- Estimated primary bytes: 524,288,000
- Decode path: Parse the GGUF v3 header with struct, using a range GET of the first 8 MiB (243 tensors, 33 KV). Tensor offsets are relative to the aligned data start. For each chosen layer, range-GET exactly 18,022,400 bytes (102,400 blocks x 176 B). Q5_K block layout: d f16, dmin f16, scales[12], qh[32], qs[128]. Following llama.cpp dequantize_row_q5_K, for chunk j=0..3: weights 64j..64j+31 = (qs[32j+l] & 0xF) + 16*((qh[l]>>(2j))&1); weights 64j+32..64j+63 = (qs[32j+l] >> 4) + 16*((qh[l]>>(2j+1))&1). Write one uint8 file per tensor. Pure stdlib; self-test on a synthetic block.
- Novelty kind: new_content_same_modality
- Measurement type: nn_quantized_integer_weights
- Instrument line: llama.cpp GGUF Q5_K k-quant (5-bit asymmetric, sub-block 6-bit scale+min)
- Archive collection: Hugging Face Hub (microsoft official GGUF)
- Novelty evidence: novelty.py --terms phi-4 q5_k Q5_K: no match in recipes, registry, ledger or downstream. No Q5_K family exists. Accepted 8-bit weight-code families are E2M1 4-bit (gpt-oss), GPTQ int4 (Qwen2.5-14B), Q6_K 0-63 (Mistral bartowski), Q3_K -4..3 (Qwen2.5-7B), ternary (BitNet), FP8 E4M3 (DeepSeek) and Q8_0 (SmolLM2). Q2_K (granite) was rejected as a clone of genomes_u8. Q5_K is the only k-quant using an asymmetric per-sub-block min with a 32-level alphabet. Expected H0 is about 4.3-4.7 bits, which falls between GPTQ/E2M1 (~3.9) and Q6_K (~5.2). Ratio estimates of ~1.75x vs ~2.07x and ~1.4x give |log| differences of about 0.15-0.2, well above the 5% d_bf threshold. Different model (phi-4 14B, phi3 architecture) and publisher (Microsoft official).
- Homogeneity: One tensor role (attn_output, all 40 are type 13 = Q5_K per the parsed header), one quant format, one model and file revision. The tensors are identical in shape (5120x5120). No other tensor types or scales are mixed in.
- Risks: This fills a gap in a known modality rather than adding a new regime; Strict v2 could still find it close to Q6_K or E2M1 if fdist's histogram-shape features look past the alphabet size. 20 of 40 layers are taken so the output stays under the 1 GB cap (all 40 would be 1.05 GB). An honest label is new_content_same_modality.
- Probe evidence: Range GET bytes 0-8 MiB of phi-4-Q5_K.gguf (HTTP 200 via resolve; content-length 10,604,187,840). Parsed GGUF v3: 243 tensors, file_type 17 (Q5_K_M), general.license mit, block_count 40, embedding 5120. blk.0.attn_output.weight is [5120,5120] type 13 at data offset 774,758,400, and blk.0.attn_qkv at 792,780,800, so the stride is 18,022,400 B = 102,400 x 176 B. All 40 attn_output tensors are type 13. Repo sha 6edc2ef6664b739a8e11e62f2672ff6afe0c15ac, not gated.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261220_063818_981166.jsonl`).
