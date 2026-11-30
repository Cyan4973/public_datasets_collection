# Qwen2.5-7B-Instruct-AWQ (official Qwen, Apache-2.0): Per-Group 4-bit AWQ Dequantization Scale Tensors (group_size 128), Native IEEE Float16

- Candidate id: `hf_qwen25_7b_instruct_awq_group_scales_f16`
- Width: float16
- Quantity: AWQ per-group dequantization scale factors (the 'scales' tensors of every quantized linear layer: q/k/v/o_proj, gate/up/down_proj; 28 layers), each value being the f16 multiplier for one 128-weight group of one output channel. All positive, roughly 1e-3 to 1.3e-2, log-normal-like, with strong per-channel structure. float_format = "ieee754".
- Source: https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-AWQ
- Resources: https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-AWQ/resolve/main/model-00001-of-00002.safetensors, https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-AWQ/resolve/main/model-00002-of-00002.safetensors, https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-AWQ/resolve/main/model.safetensors.index.json, https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-AWQ/resolve/main/config.json
- License: Apache-2.0
- License evidence: https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-AWQ/blob/main/LICENSE
- License quote: HF API cardData.license = 'apache-2.0' for Qwen/Qwen2.5-7B-Instruct-AWQ; the repo ships the Apache License 2.0 text in its LICENSE file (it covers the released weights, which include the AWQ scale tensors).
- Natural record: One '*.scales' tensor of one quantized linear module (e.g. model.layers.0.mlp.down_proj.scales [148,3584]; gate/up [28,18944]; q/o [28,3584]; k/v [28,512] = 14,336 values, the smallest). 196 tensors in total (168 in shard 1, 28 in shard 2).
- Estimated samples: 196
- Estimated primary values: 50,978,816
- Estimated download bytes: 102,100,000
- Estimated primary bytes: 101,957,632
- Decode path: Get the 8-byte LE header length plus the JSON header of each safetensors shard with curl range requests (shard 1 header 70,456 bytes, shard 2 11,896 bytes). For every key ending in '.scales' (dtype F16), fetch exactly bytes [8+hdr+begin, 8+hdr+end) with curl -r. Each tensor is contiguous, so only ~102 MB of the 4.6 GB checkpoint is transferred. The values are copied verbatim as little-endian IEEE binary16, checked with struct.unpack('<e'). Pin the commit sha and per-tensor offsets and sizes. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: nn_quantization_scales
- Instrument line: qwen25_7b_instruct_awq_gemm_w4g128
- Archive collection: huggingface.co/Qwen
- Novelty evidence: measurement_type nn_quantization_scales exists only at 8-bit (hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8, power-of-two exponents). No 16-bit float quantization-scale family exists locally or downstream (novelty.py --terms 'awq scales' finds nothing; --type nn_quantization_scales shows one 8-bit member). The only Qwen match is hf_qwenmath_qwen25_7b_lastlayer_hidden_bf16 (activations from another repo, not weights or scales). Unlike Gaussian weight tensors (Pythia f16 was rejected as near susy_axial_met), these are strictly positive, sign bit always 0, with a narrow log-normal exponent band and a smooth per-output-channel structure, so the byte and lane statistics should differ.
- Homogeneity: One checkpoint, one quantization run (AWQ GEMM, 4-bit, group 128, zero_point true), one dtype (F16), one semantic: per-group scale. Module types differ in shape, but all are the same quantity from the same algorithm. Emit only '.scales'; exclude qweight/qzeros (packed int32) and unquantized F16 'weight' (embeddings/norms/lm_head) and 'bias'.
- Risks: zlsim could find positive small f16 values close to some existing f16 family; no measurement exists yet. The scales are a derived operational numeric, an artifact computed by the AWQ quantizer and pinned in the released checkpoint, so declare series_kind derived_operational_numeric. HF LFS range requests go through a 302 to a CDN with Range support (verified: accept-ranges: bytes, content-length 3,996,422,976).
- Probe evidence: HF API: license apache-2.0, two safetensors shards. Range-read headers: shard1 has scales F16 x168 = 87,392,256 bytes, shard2 has scales F16 x28 = 14,565,376 bytes. Sample offsets: layers.0.mlp.down_proj.scales [148,3584] @ [3908402176,3909463040]; k_proj.scales [28,512]. Two 4 KB range reads decoded: down_proj min 0.00213, max 0.01254, median 0.00342; k_proj min 0.00141, max 0.0133, median 0.00675. config.json quantization_config: awq, bits 4, group_size 128, version gemm.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_055947_281440.jsonl`).
