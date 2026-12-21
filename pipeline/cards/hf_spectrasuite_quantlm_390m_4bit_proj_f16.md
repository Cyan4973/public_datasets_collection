# SpectraSuite QuantLM 390M 4-bit Unpacked (Apache-2.0): Post-Training 4-bit Group-128 Quantized LLaMA-Architecture Linear Projection Weights (q/k/v/o, gate/up/down, all 24 layers), Released Dequantized to FP16 (per-128-group uniform lattices, <=16 levels incl. 0), Native IEEE Float16 (float_format = ieee754), One Tensor per Sample

- Candidate id: `hf_spectrasuite_quantlm_390m_4bit_proj_f16`
- Width: float16
- Quantity: Trained LLM linear-projection weight values after 4-bit group-wise (group size 128 along the input dimension) quantization, stored by the publisher as dequantized IEEE binary16: each 128-value run takes at most 16 uniformly spaced levels (code x per-group scale, symmetric around an exact 0)
- Source: https://huggingface.co/SpectraSuite/QuantLM_390M_4bit_Unpacked
- Resources: https://huggingface.co/SpectraSuite/QuantLM_390M_4bit_Unpacked/resolve/827419f57e01dd4d567429ca4359bd6035a139a5/model.safetensors, https://huggingface.co/SpectraSuite/QuantLM_390M_4bit_Unpacked/resolve/827419f57e01dd4d567429ca4359bd6035a139a5/README.md, https://huggingface.co/SpectraSuite/QuantLM_390M_4bit_Unpacked/resolve/827419f57e01dd4d567429ca4359bd6035a139a5/config.json, https://huggingface.co/api/models/SpectraSuite/QuantLM_390M_4bit_Unpacked?blobs=true
- License: Apache-2.0
- License evidence: https://huggingface.co/SpectraSuite/QuantLM_390M_4bit_Unpacked/resolve/827419f57e01dd4d567429ca4359bd6035a139a5/README.md
- License quote: ---\nlicense: apache-2.0\n--- ... QuantLM, unpacked to FP16 format - compatible with FP16 GEMMs. ... * License: Apache 2.0
- Natural record: One linear-projection weight tensor (model.layers.{0..23}.self_attn.{q,k,v,o}_proj.weight 1024x1024 and model.layers.{0..23}.mlp.{gate,up}_proj.weight 2560x1024, down_proj 1024x2560), copied unchanged in row-major order; embed_tokens/lm_head/norms (not quantized) excluded
- Estimated samples: 168
- Estimated primary values: 289,406,976
- Estimated download bytes: 580,000,000
- Estimated primary bytes: 578,813,952
- Decode path: curl byte ranges: 8-byte little-endian u64 header length, JSON header (dtype F16, shape, data_offsets), then each tensor's raw little-endian binary16 bytes copied verbatim (no conversion). Pure stdlib (struct/json). Identical mechanics to the accepted hf_spectrasuite_trilm_390m_ternary_proj_f16 recipe.
- Novelty kind: new_quantity
- Measurement type: nn_weights
- Instrument line: SpectraSuite QuantLM post-training 4-bit group-128 quantized LLaMA-architecture LLM (from FloatLM 390M), unpacked FP16 release
- Archive collection: huggingface.co/SpectraSuite
- Novelty evidence: novelty.py --url: no same-path match (only huggingface.co host); --terms QuantLM GPTQ: only hf_qwen25_14b_instruct_gptq_int4_o_proj_codes_u8 (8-bit native integer codes from a different model, not dequantized f16 values). Registry/ledger have no QuantLM entry. 16-bit nn_weights currently holds dense f16 (SmolLM2), 2:4-pruned f16 (TinyLlama), ternary {-s,0,+s} per tensor f16 (TriLM, STRONG) and AWQ group scales f16; none has a per-128-group 16-level lattice regime. Probe: 390M gate_proj layer 5 has mean 13.96 distinct levels per 128-value group (max 16), 14.9% exact zeros, zlib 1.80 on the f16 bytes; 1.1B q/down_proj have 11-15 levels per group, order-0 entropy 8.2-9.3 bits over 679-1723 distinct halves, zlib 1.81. TriLM by contrast has 3-4 symbols per tensor.
- Homogeneity: One model, one quantizer (4-bit, group 128), one dtype, one tensor role family (LLaMA linear projections); all 168 tensors share the same per-group lattice regime. Embeddings, lm_head and RMSNorm weights (unquantized dense f16) are excluded. Only the 4-bit variant is proposed (3/6/8-bit siblings deliberately not bundled).
- Risks: (1) The judge may read dequantized f16 as a widening of 4-bit codes (cf. the unsloth DeepSeek bf16 screen-out). Counter: SpectraSuite publishes QuantLM only as FP16 'Unpacked' (there is no packed/native-code release), and the same publisher's TriLM Unpacked f16 was accepted STRONG. (2) Same publisher and lineage as TriLM (new_quantity, not new_source). (3) The quantization method is described by SpectraSuite as post-training quantization of FloatLM; the per-group lattice was verified empirically, not taken from the model card.
- Probe evidence: HF API: SpectraSuite/QuantLM_390M_4bit_Unpacked sha 827419f57e01dd4d567429ca4359bd6035a139a5, cardData.license=apache-2.0, gated=False, model.safetensors 784,984,216 bytes. Range-read safetensors header: 219 tensors, 168 *_proj.weight F16 totaling 578,813,952 bytes (96x[1024,1024], 48x[2560,1024], 24x[1024,2560]); a 1 MiB range of layers.5.mlp.gate_proj decoded: mean 13.96 levels per 128-group, zlib 1.801. Also probed QuantLM_1.1B_4bit/3bit (3-bit: 6-8 levels per group, zlib 2.78) to confirm the lattice structure. Total probe transfer about 6 MB.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_16bit/scout.20261221_025144_193365.jsonl`).
