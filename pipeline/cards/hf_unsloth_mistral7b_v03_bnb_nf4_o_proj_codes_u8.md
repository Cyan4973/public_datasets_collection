# Mistral-7B-Instruct-v0.3 bitsandbytes 4-bit Checkpoint (unsloth/mistral-7b-instruct-v0.3-bnb-4bit, Apache-2.0): Native NF4 (NormalFloat-4, quantile-optimal) Weight Codes of the Attention o_proj Matrices (4096x4096, blocksize 64, double-quantized absmax), Unpacked from the 2-per-Byte U8 Storage Tensor, One Layer Matrix per Sample (all 32 layers), UInt8

- Candidate id: `hf_unsloth_mistral7b_v03_bnb_nf4_o_proj_codes_u8`
- Width: uint8
- Quantity: Per-weight NF4 code index 0..15 (index into the 16-entry NormalFloat quant_map; value = quant_map[code] * absmax_block). Code 7 is exact zero; levels are the N(0,1) quantiles, so the codes are designed to be near-equiprobable.
- Source: https://huggingface.co/unsloth/mistral-7b-instruct-v0.3-bnb-4bit
- Resources: https://huggingface.co/unsloth/mistral-7b-instruct-v0.3-bnb-4bit/resolve/main/model.safetensors, https://huggingface.co/unsloth/mistral-7b-instruct-v0.3-bnb-4bit/resolve/main/config.json
- License: Apache-2.0
- License evidence: https://huggingface.co/unsloth/mistral-7b-instruct-v0.3-bnb-4bit/raw/main/README.md
- License quote: license: apache-2.0 ... base_model: mistralai/Mistral-7B-Instruct-v0.3 (model card front matter; the base Mistral-7B-Instruct-v0.3 is also Apache-2.0)
- Natural record: One complete model.layers.N.self_attn.o_proj.weight tensor (4096x4096 = 16,777,216 NF4 codes), N = 0..31
- Estimated samples: 32
- Estimated primary values: 536,870,912
- Estimated download bytes: 268,600,000
- Estimated primary bytes: 536,870,912
- Decode path: download.sh fetches the 8-byte safetensors header length, then the 168,120-byte JSON header, then one HTTP Range GET per o_proj '.weight' U8 tensor (8,388,608 bytes each, shape [8388608,1]). It also fetches the matching '.quant_state.bitsandbytes__nf4' JSON blob (~173 B) and checks quant_type=='nf4', blocksize==64, shape==[4096,4096]. Pin the commit (x-repo-commit d5f623888f1415cf89b5c208d09cb620694618ee, file etag ad7ed449...) and the byte offsets. build.sh (pure stdlib) unpacks each byte into two codes, high nibble first (bitsandbytes packing order), giving the row-major [out,in] code matrix. Write raw uint8 per layer.
- Novelty kind: new_quantity
- Measurement type: nn_weights
- Instrument line: bitsandbytes NF4 4-bit blockwise quantizer (double-quant absmax)
- Archive collection: Hugging Face Hub (unsloth)
- Novelty evidence: novelty.py --terms nf4 bitsandbytes absmax: no matches in recipes, registry, ledger, downstream or downstream_registry. The URL matches only the shared huggingface.co host. No Mistral model appears anywhere in the registry or ledger (grep count 0). Existing 8-bit weight families are GGUF Q8_0 (h0 ~7.65), BitNet ternary (h0 ~1.55), MXFP4 E2M1 codes and E8M0/E4M3 scales (pipeline), FP8 E4M3 DeepSeek and pruned ONNX u8. None is a quantile-optimal near-equiprobable 16-level code. In the zlsim 8-bit library, the nearest iid families by entropy are mast_fuse_fuv_ttag_raw_pha_u8 (h0 4.18, h1 4.13), proteins_u8 (4.09/3.77) and pfam (3.93/3.43). Voyager PWS 4-bit codes are strongly autocorrelated (h0 2.9, h1 0.8), so they are far away.
- Homogeneity: One tensor role (attention output projection) from one model, one quantizer (bnb NF4, blocksize 64, nested absmax) and the same 4096x4096 shape in every sample. absmax/nested scales, quant_map and the other projections (q/k/v/gate/up/down) are excluded, so there are no symmetric siblings or interleaving.
- Risks: (1) Near-iid 16-symbol data: Strict v2 d_bf against FUSE TTAG PHA (iid 4.18 bits) may be only ~6% apart, so the margin is moderate. Card/delta/range features should separate them, since FUSE spans a wider value range. (2) The pipeline also proposes Qwen2.5-14B GPTQ codes (bell, h0 3.47). The two differ by ~11% in entropy and have different shapes, but a judge may question two 4-bit-code families. (3) Hugging Face rate limiting (one 429 seen during scouting): download.sh should make 32 large range requests with retries rather than many small ones. (4) unsloth repo is a community conversion of the Apache base; the license is stated on the card.
- Probe evidence: Range GET bytes 0-0 on model.safetensors returned 206; content-length 4,138,270,819. Header parsed: 224 U8 NF4 weight tensors; o_proj U8 [8388608,1] per layer. quant_state for layers.16.mlp.down_proj = {"quant_type": "nf4", "blocksize": 64, "dtype": "bfloat16", "shape": [4096, 14336], "nested_blocksize": 256, ...}. I downloaded a 1 MB slice of layers.16.self_attn.o_proj (2,000,000 codes): H0 3.883, H1-conditional 3.882, xz 0.508, all 16 codes present, histogram unimodal around code 6-7 (0:36807 ... 6:185792 ... 15:34446). The same probe on Qwen2.5-7B bnb gave H0 3.85-3.86, so the regime is consistent across models.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_132315_384470.jsonl`).
