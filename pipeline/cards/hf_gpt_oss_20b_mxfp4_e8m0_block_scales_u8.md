# OpenAI gpt-oss-20b Official MXFP4 Checkpoint: Native E8M0 (UInt8 biased power-of-two) Per-32-Element Block Scales of the MoE Expert Weight Tensors

- Candidate id: `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8`
- Width: uint8
- Quantity: OCP Microscaling (MXFP4) shared block scale exponent, stored as UE8M0 (unsigned 8-bit biased exponent, scale = 2^(code-127)), one per 32 FP4 weights along the input dimension of each MoE expert down_proj / gate_up_proj matrix
- Source: https://huggingface.co/openai/gpt-oss-20b
- Resources: https://huggingface.co/openai/gpt-oss-20b/resolve/main/model-00000-of-00002.safetensors, https://huggingface.co/openai/gpt-oss-20b/resolve/main/model-00001-of-00002.safetensors, https://huggingface.co/openai/gpt-oss-20b/resolve/main/model-00002-of-00002.safetensors, https://huggingface.co/openai/gpt-oss-20b/resolve/main/model.safetensors.index.json
- License: Apache-2.0
- License evidence: https://huggingface.co/openai/gpt-oss-20b/resolve/main/LICENSE
- License quote: LICENSE file: 'Apache License Version 2.0, January 2004'; model card front matter 'license: apache-2.0' and 'Permissive Apache 2.0 license: Build freely without copyleft restrictions or patent risk'
- Natural record: One complete *_scales tensor (one per projection per layer): model.layers.L.mlp.experts.down_proj_scales [32 experts,2880,90] = 8,294,400 bytes, or gate_up_proj_scales [32,5760,90] = 16,588,800 bytes, in native C order (expert, output row, block)
- Estimated samples: 48
- Estimated primary values: 597,196,800
- Estimated download bytes: 597,400,000
- Estimated primary bytes: 597,196,800
- Decode path: curl one-byte-aligned HTTP Range GETs: bytes 0-7 give the little-endian u64 header length N, then bytes 8..8+N-1 are the JSON header; for each tensor named '*_scales' (dtype U8) fetch 8+N+data_offsets[0] .. 8+N+data_offsets[1]-1 from its shard (index.json maps names to shards). The payload is already raw uint8; write it verbatim. Pure stdlib (json, struct). Verify length = prod(shape) and min/max inside ~110-135. Do NOT fetch *_blocks tensors (4.2 GB/shard).
- Novelty kind: new_quantity
- Measurement type: nn_quantization_scales
- Instrument line: openai_gpt_oss_mxfp4
- Archive collection: huggingface.co/openai
- Novelty evidence: novelty.py --url https://huggingface.co/openai/gpt-oss-20b --terms gpt-oss mxfp4 scales: no recipe, registry, ledger or downstream match (only an unrelated 'scales' term hit on tcia_ldct). Existing 8-bit nn_weights are smollm2/llama Q8_0 int8 weight values (bell-shaped) and the rejected Whisper u8 weights. Block-scale exponents are a different quantity: a narrow, low-entropy (H0 1.3-2.2 bits) power-of-two exponent lattice with 7-10 distinct codes, not weight magnitudes.
- Homogeneity: One model, one quantization recipe (MXFP4, block 32, E8M0), one quantity. Two natural sub-series that should be kept as separate series: down_proj_scales (probed mode 120, range 118-127) and gate_up_proj_scales (mode 121, range 119-125). All 24 layers, both projections: the whole population (~597 MB), no subsampling.
- Risks: Low entropy: about 41-48% of bytes are the modal value and only 7-10 distinct codes in probed windows, so a judge could call it near-degenerate. It is not plateau-dominated like the NRC case, and the per-row and per-expert structure is genuine. zlsim nearest neighbours are unknown; small-alphabet categorical u8 families (IMS snow categories, SCL) could be close on entropy features but sit at different value offsets. HF Xet redirect: range requests work (probed). Cost: the download is 597 MB, all of it kept.
- Probe evidence: HF API siblings list and LICENSE fetched. Safetensors headers of all 3 shards read with range GETs: shard 0 has 196 tensors, U8 4230 MB; down_proj_scales U8 [32,2880,90] and gate_up_proj_scales U8 [32,5760,90] for each of 24 layers. Fetched 200 kB of payload mid-tensor. layer0 down_proj_scales: distinct 10, H0 2.15, top (120 41%, 121 23%, 119 18%, 122 10%), min 118, max 127. gate_up_proj_scales: distinct 7, H0 1.49, top (121 48%, 122 40%, 120 9%). x-linked-size of shard 1 is 4,798,702,184 (HTTP 200 after a 302).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_002714_698798.jsonl`).
