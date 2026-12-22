# IntelLabs SQFT Sparse Base Model sqft-mistral-7b-v0.3-60-base (Apache-2.0): Wanda Unstructured 60%-Sparse Mistral-7B-v0.3 Attention Value-Projection Weights (self_attn.v_proj, 1024x4096, all 32 layers), Native IEEE Float16 (float_format = ieee754), One Tensor per Sample

- Candidate id: `hf_intellabs_sqft_mistral7b_v03_wanda60_v_proj_f16`
- Width: float16
- Quantity: Trained LLM attention value-projection weight matrices after Wanda pruning (|W| times input-activation-norm saliency, pruned per output row). Exactly 60% of each row is binary16 zero. The surviving weights have a magnitude gap around zero (min nonzero |w| about 8e-5, median about 5.6e-3, max about 0.11).
- Source: https://huggingface.co/IntelLabs/sqft-mistral-7b-v0.3-60-base
- Resources: https://huggingface.co/IntelLabs/sqft-mistral-7b-v0.3-60-base/resolve/b2d0bf095f669ec5adcfdb4ca06a586bf570a289/model-00001-of-00003.safetensors, https://huggingface.co/IntelLabs/sqft-mistral-7b-v0.3-60-base/resolve/b2d0bf095f669ec5adcfdb4ca06a586bf570a289/model-00002-of-00003.safetensors, https://huggingface.co/IntelLabs/sqft-mistral-7b-v0.3-60-base/resolve/b2d0bf095f669ec5adcfdb4ca06a586bf570a289/model-00003-of-00003.safetensors, https://huggingface.co/IntelLabs/sqft-mistral-7b-v0.3-60-base/resolve/b2d0bf095f669ec5adcfdb4ca06a586bf570a289/model.safetensors.index.json
- License: Apache-2.0
- License evidence: https://huggingface.co/IntelLabs/sqft-mistral-7b-v0.3-60-base/blob/b2d0bf095f669ec5adcfdb4ca06a586bf570a289/README.md
- License quote: license: apache-2.0 ... Source Model: mistralai/Mistral-7B-v0.3 - Sparse Method: Wanda - Sparsity: 60% - Quantization: No ... ## License Apache-2.0
- Natural record: One complete v_proj weight tensor ([1024, 4096] = 4,194,304 float16 values, 8.39 MB) per transformer layer, 32 layers. Fetch by exact safetensors byte range from the header data_offsets, using 8 + header_len + offset. The weight_map spreads them over shard 1 (11), shard 2 (12) and shard 3 (9).
- Estimated samples: 32
- Estimated primary values: 134,217,728
- Estimated download bytes: 268,600,000
- Estimated primary bytes: 268,435,456
- Decode path: Pure stdlib: range GET the first 8 bytes (u64 LE header length) and the JSON header of each shard, then range GET each model.layers.N.self_attn.v_proj.weight span. dtype F16 is confirmed in the header. Write the raw little-endian binary16 words unchanged. Verify: dtype F16, shape [1024,4096], about 60% zeros (0x0000/0x8000) per 4096-wide row, sha256 of each span.
- Novelty kind: new_content_same_modality
- Measurement type: nn_weights
- Instrument line: Wanda unstructured magnitude x activation pruning (SQFT, Intel Labs) of Mistral-7B-v0.3
- Archive collection: huggingface.co/IntelLabs
- Novelty evidence: novelty.py --terms sqft/wanda/sqft-mistral returns no match. 16-bit nn_weights already holds dense f16 weights (smollm, smolllm2), ternary TriLM f16, the 4-bit dequant QuantLM in the pipeline, and hf_redhatai_tinyllama_pruned24_down_proj_f16 (semi-structured 2:4, exactly 50% zeros). This is a different sparsity process: unstructured, activation-aware, per-row 60%. The bytes differ measurably. My probes show zlib-9 of 2.32x (layer 0) and 2.47x (layer 31) on 128 KB slices, versus 1.68-1.71x reported in the tinyllama 2:4 README. |log| ratio is about 0.3, well beyond the d_bf 5% clone threshold. Zero runs are unstructured rather than locked to a 4-element lattice. hf_intel_pruneofa_bert_sparse90 (unstructured) is at 32-bit only.
- Homogeneity: One tensor role (attention v_proj), one model, one pruning recipe (Wanda 60%), one dtype (F16), one shape for all 32 samples. Other roles (q/k/o/gate/up/down) and the 30/40/50% sibling models are deliberately excluded.
- Risks: Same modality as accepted nn_weights families (new content, not new modality). The Strict v2 nearest neighbour is probably tinyllama 2:4, but the zero fraction (0.60 vs 0.50) and compression ratio (2.3-2.5x vs 1.7x) both differ. The derived model's Apache-2.0 card is explicit, and the base Mistral-7B-v0.3 is also Apache-2.0. Downloads are byte-range reads out of 4.5-5 GB shards, so whole shards must never be fetched. Pin revision b2d0bf09.
- Probe evidence: HF API: revision sha b2d0bf095f669ec5adcfdb4ca06a586bf570a289, three shards (4,949,453,696 / 4,999,819,232 / 4,546,807,712 B), cardData license apache-2.0. config.json gives torch_dtype float16, 32 layers, hidden 4096. Shard-1 header (11,128 B) has model.layers.0.self_attn.v_proj.weight F16 [1024,4096]. Shard 3 has model.layers.31.self_attn.v_proj.weight F16 [1024,4096]. 128 KB range probes: layer-0 k_proj zero fraction 0.59985 (2457/4096 in row 0), 1,909 distinct codes, zlib-9 2.32x. Layer-31 v_proj zero fraction 0.59985, 1,151 distinct codes, zlib-9 2.47x. One-byte range GET on shard 3 returned 206.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_16bit/scout.20261221_230929_849086.jsonl`).
