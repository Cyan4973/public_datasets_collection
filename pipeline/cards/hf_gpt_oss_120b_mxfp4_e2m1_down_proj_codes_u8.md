# OpenAI gpt-oss-120b Official MXFP4 Checkpoint: Native FP4 (E2M1) Weight Codes of the MoE Expert down_proj Matrices, Unpacked from the 2-per-Byte *_blocks Tensors, One Expert Matrix (2880x2880) per Layer, UInt8

- Candidate id: `hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8`
- Width: uint8
- Quantity: OCP Microscaling FP4 E2M1 element codes (4-bit sign/exponent/mantissa bit pattern, 0-15: 0-7 = +{0,0.5,1,1.5,2,3,4,6}, 8-15 = the same magnitudes negated) of the trained MoE expert down-projection weights. Each code is scaled by a shared per-32-element E8M0 exponent, which is not collected here.
- Source: https://huggingface.co/openai/gpt-oss-120b
- Resources: https://huggingface.co/openai/gpt-oss-120b/resolve/b5c939de8f754692c1647ca79fbf85e8c1e70f8a/model.safetensors.index.json, https://huggingface.co/openai/gpt-oss-120b/resolve/b5c939de8f754692c1647ca79fbf85e8c1e70f8a/model-00000-of-00014.safetensors, https://huggingface.co/openai/gpt-oss-120b/resolve/b5c939de8f754692c1647ca79fbf85e8c1e70f8a/model-00014-of-00014.safetensors
- License: Apache-2.0
- License evidence: https://huggingface.co/openai/gpt-oss-120b/raw/b5c939de8f754692c1647ca79fbf85e8c1e70f8a/README.md
- License quote: license: apache-2.0 ... Permissive Apache 2.0 license: Build freely without copyleft restrictions or patent risk
- Natural record: One MoE expert's complete down_proj weight matrix: the contiguous [2880 rows, 90 blocks, 16 bytes] slice of model.layers.L.mlp.experts.down_proj_blocks (U8 [128,2880,90,16]) for a fixed expert index. That is 4,147,200 packed bytes, unpacked low nibble first into 8,294,400 uint8 codes. Proposed: expert 0 of each of the 36 layers, 36 samples.
- Estimated samples: 36
- Estimated primary values: 298,598,400
- Estimated download bytes: 149,500,000
- Estimated primary bytes: 298,598,400
- Decode path: Pure stdlib. curl range GET of the first 8 bytes plus the JSON header of each shard (the header length is a u64 LE; shard 0's header is 4,640 bytes) gives each tensor's data_offsets. Then curl a byte range of exactly expert e's slice: base = 8 + hdr_len + off_start + e*4,147,200, length 4,147,200. In Python, for each byte b emit b & 0x0F, then b >> 4. This is the element order of the gpt-oss / transformers MXFP4 dequantizer (lookup[low], lookup[high]); the builder should confirm it against the reference code. Write a raw uint8 .bin per expert matrix. Self-test on synthetic bytes. Verify per sample: 16 distinct codes, mirrored sign histogram, size 8,294,400.
- Novelty kind: new_quantity
- Measurement type: nn_weights
- Instrument line: OpenAI gpt-oss-120b MoE transformer, OCP MXFP4 (E2M1 elements + E8M0 per-32 scales) official release checkpoint
- Archive collection: huggingface
- Novelty evidence: novelty.py --terms e2m1 mxfp4 gpt-oss matches only hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8 and its two downstream scale families. That recipe's README says it 'never downloads the FP4 *_blocks payload' and keeps only the 20b E8M0 exponents. This candidate uses a different checkpoint file (120b, 15 shards at revision b5c939de) and a different tensor (the FP4 element codes, not the exponents), so it is not a column slice of an already-downloaded file. The nn_weights type at 8-bit holds only BitNet ternary, SmolLM2 Q8_0 int8 and the E8M0 scales. Int8 bell-shaped weights (Whisper MatMulInteger) were rejected as noise-like. FP4 codes have a different histogram shape (non-monotone comb, see probe).
- Homogeneity: One projection type (down_proj) and one format (MXFP4 E2M1) from one checkpoint, so all samples share one generation process. gate_up_proj is deliberately left out as a statistically similar sibling. Scales and biases are not mixed in.
- Risks: (1) A 4-bit near-iid code stream (H1 is about H0, 3.86 vs 3.88 bits) might sit close to other near-iid low-cardinality u8 families in Strict v2. The best hope is its comb histogram (code 2 = 10%, 3 = 5.5%, 4 = 8.5%, 7 = 1.6%, mirrored at 8-15). Voyager PWS wideband 4-bit codes are the closest 0-15 family, but they are a correlated waveform. (2) The judge could argue gpt-oss = an already-mined model family. It is a separate 120b checkpoint and the never-collected FP4 tensor. (3) Nibble order: low then high is standard, but confirm it against the openai/transformers dequant code.
- Probe evidence: HF API: openai/gpt-oss-120b sha b5c939de, cardData license apache-2.0, 15 model-*.safetensors shards. The index lists 36 down_proj_blocks tensors (one per layer) across shards 00000-00014. A range GET of shard 0's 4,640-byte header shows down_proj_blocks U8 [128,2880,90,16] (530,841,600 B) and scales U8 [128,2880,90]. A one-byte range GET -L on shard 00014 returned 206. A 1 MB slice (expert 5, layer 25) unpacked to 2M codes: frequencies 0:.059 1:.079 2:.100 3:.055 4:.085 5:.062 6:.045 7:.016, mirrored at 8-15. H0 3.877, H1 3.861 bits, zlib 1.89x, lzma 1.97x.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_002459_184198.jsonl`).
