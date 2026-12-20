# Qwen2.5-7B-Instruct Official GGUF (Qwen, Apache-2.0) q3_k_m File: Native llama.cpp Q3_K 3-bit K-Quant Weight Codes (q in [-4,3], 256-weight super-blocks with 6-bit sub-block scales) of the Attention attn_q Matrices (3584x3584), Unpacked from the qs/hmask Bit Planes, One Layer Matrix per Sample (all 28 layers), Int8

- Candidate id: `hf_qwen25_7b_instruct_gguf_q3k_attn_q_codes_i8`
- Width: int8
- Quantity: Signed 3-bit integer weight codes q = ((qs>>shift)&3) - (hmask bit set ? 0 : 4), in [-4,3], exactly as llama.cpp dequantize_row_q3_K defines them, in element order. The super-block d and the 6-bit sub-block scales are not collected.
- Source: https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF
- Resources: https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main/qwen2.5-7b-instruct-q3_k_m.gguf
- License: Apache-2.0
- License evidence: https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/blob/main/LICENSE
- License quote: license: apache-2.0 / license_link: https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/blob/main/LICENSE (model card front matter; repo ships the Apache License 2.0 text)
- Natural record: One complete GGUF tensor blk.N.attn_q.weight (ggml type 11 = Q3_K, dims [3584,3584]) per sample, for all 28 layers (12,845,056 codes each).
- Estimated samples: 28
- Estimated primary values: 359,661,568
- Estimated download bytes: 160,000,000
- Estimated primary bytes: 359,661,568
- Decode path: curl range-fetches the first ~6 MB, enough for the GGUF v3 header (KV metadata and 339 tensor infos; data_start = 5,953,440 with alignment 32). A pure-Python GGUF parser takes the type and offset of each blk.N.attn_q.weight and asserts type==11. curl then range-fetches each tensor span: 12,845,056/256 super-blocks x 110 bytes = 5,519,360 bytes. Per 110-byte block_q3_K: hmask[32], qs[64], scales[12], d(f16). For each 128-half n and each shift in (0,2,4,6), for l in 0..31: q = ((qs[32n+l]>>shift)&3) - (0 if hmask[l] & m else 4), with m doubling each shift step. Write int8. A self-test re-packs the codes byte-exactly against the hmask/qs planes. Pin revision bb5d59e06d9551d752d08b292a50eb208b07ab1f.
- Novelty kind: new_quantity
- Measurement type: nn_weights
- Instrument line: llama.cpp GGUF Q3_K k-quant (q3_k_m mix), official Qwen release, Qwen2.5-7B-Instruct
- Archive collection: huggingface.co/qwen
- Novelty evidence: No local, registry, ledger or downstream match for Q3_K, q3_k_m or this GGUF file. The Qwen2.5-7B term matches are different files: an AWQ f16 scales recipe from Qwen2.5-7B-Instruct-AWQ and a hidden-states dataset. Accepted 8-bit weight-code alphabets: ternary (bitnet, 3 symbols), int4/E2M1 (16 symbols, H0 ~3.86), Q6_K (64), Q8_0/FP8 (256). An 8-symbol 3-bit alphabet with H0 2.87 and xz 0.38 fills the gap between ternary and 4-bit. d_bf against E2M1 (xz 0.508) is about 0.29, far over the 5% threshold. Its distribution is also asymmetric, with extra mass at the clipped -4 code.
- Homogeneity: One tensor role (attn_q; every layer is type Q3_K in q3_k_m, checked in the header), one quantizer and file, identical shape in every layer. One code per weight, no scales mixed in. attn_v and ffn_down (Q4_K/Q5_K in this mix) and the other projections are excluded.
- Risks: Near-iid small-alphabet codes are compressed mostly by order-0 entropy, so the judge may see this as a ladder sibling of the accepted int4 and ternary families. The byte statistics clearly separate (different alphabet size and entropy), but fdist must still exceed 0.15. Imatrix-free Q3_K codes show a -4 clipping spike, which is genuine. Decoding needs care with the hmask bit indexing; mitigated by the re-pack self-test.
- Probe evidence: API: apache-2.0, not gated, sha bb5d59e0. Range GET of 12 MB parsed: general.file_type 12 (Q3_K_M), 339 tensors, data_start 5953440. Tensor types: attn_q/attn_k/ffn_gate/ffn_up are type 11 (Q3_K, 28 each); attn_output, most attn_v and most ffn_down are type 12. blk.0.attn_q.weight [3584,3584] type 11 at offset 347262976. Decoded 9000 super-blocks (990 KB): code counts -4:172734, -3:141524, -2:257028, -1:407185, 0:490661, 1:408530, 2:256691, 3:169647. H0 2.870, xz 0.382, zlib 0.413.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261219_235903_582486.jsonl`).
