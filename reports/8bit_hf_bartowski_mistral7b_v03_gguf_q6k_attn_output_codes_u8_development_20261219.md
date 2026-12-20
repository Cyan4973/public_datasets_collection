# Mistral-7B-Instruct-v0.3 GGUF Q6_K attn_output weight codes uint8 development

## Outcome

Accepted `hf_bartowski_mistral7b_v03_gguf_q6k_attn_output_codes_u8`. It holds the native llama.cpp Q6_K weight codes (0..63) of the attention output projection of all 32 transformer blocks of bartowski's imatrix Q6_K quantization of Mistral-7B-Instruct-v0.3.

This is new content in an existing modality, quantized NN weight codes; it is not a new modality. The 8-bit weight-code families already accepted are:
- GGUF Q8_0 int8: `smollm2_135m_q8_gguf_weights`
- FP8 E4M3 codes: `hf_deepseek_v3_0324_fp8_e4m3_shared_expert_down_proj_codes_u8`
- MXFP4 E2M1 codes: `hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8`
- GPTQ int4 codes: `hf_qwen25_14b_instruct_gptq_int4_o_proj_codes_u8`
- BitNet ternary: `hf_bitnet_b158_2b4t_ternary_weights_i8`
- ONNX u8: `hf_redhatai_bge_large_pruned50_quant_onnx_weights_u8`

Q6_K is the first 64-symbol K-quant alphabet among them. It carries a format-specific spike at code 0, with a secondary spike at code 1, on top of a bell centred at 32.

Strict v2 verdict is OK:
- The nearest family is `tr_ood:vel3d_beam_correlation_u8`: fdist 0.1947, d_bf 0.023, c_top3 0.023.
- best_bf is 1.373 (zl.fse) and the transformer gap is -0.14%.
- There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- Repository: `bartowski/Mistral-7B-Instruct-v0.3-GGUF`, revision `61fd4167fff3ab01ee1cfe0da183fa27a944db48`, pinned in every URL. Ungated (Hub API `gated: false`).
- Object: `Mistral-7B-Instruct-v0.3-Q6_K.gguf`, 5,947,248,864 B, LFS sha256 `757d75df89821a94841f341f3270b0709d36891dd8fbc41dfd059d213b54c3f5`. It is checked by a HEAD (`x-linked-size`, `x-linked-etag`) before any range is fetched.
- Header range: bytes 0..757,983, sha256 `a28a8755a6624c0c5668dc240dc5c25ac6d15c2ea882049d61a09a056d6892ee`.
- License: Apache-2.0.
  - The pinned GGUF model card front matter says `license: apache-2.0` (sha256-pinned, 8,437 B).
  - The base model card `mistralai/Mistral-7B-Instruct-v0.3` at revision `c170c708` also says `license: apache-2.0` (7,893 B).
  - The Hub API `cardData.license` is apache-2.0 for both repos.
- Quantization: llama.cpp release b2965 with an imatrix (224 entries, 228 chunks), `general.file_type` 18, `quantization_version` 2.

## Shape and conversion

- GGUF v3 header: 29 KV pairs and 291 tensor infos (226 Q6_K, 65 F32). The header ends at byte 757,971. There is no `general.alignment` key, so the default alignment of 32 places the data section at 757,984.
- Every tensor is aligned and contiguous, and the data section ends exactly at the file size.
- Natural record: one complete `blk.N.attn_output.weight` tensor, type 14, dims [4096, 4096]. It occupies 65,536 blocks x 210 B = 13,762,560 B.
- Each block `{ql[128], qh[64], int8 scales[16], f16 d}` is unpacked in llama.cpp `dequantize_row_q6_K` order into 256 codes (0..63).
- Codes are written in tensor element order, ne0 fastest: a row-major [4096 output rows, 4096 input columns] uint8 matrix.
- No dequantization and no remapping. The f16 `d` and the int8 sub-block scales are not emitted, as in the accepted GPTQ and E2M1 code families.
- Only one tensor role is collected. q/k/v/ffn, the norms, the embeddings and the output head are never requested.

## Accepted output

- Primary series: `mistral7b_v03_q6k_attn_output_codes_u8`, uint8.
- Samples: 32 (blk.0 .. blk.31), each 16,777,216 values.
- Primary values and bytes: 536,870,912.
- Download: 441,176,234 B, made up of 440,401,920 tensor bytes, the 757,984-byte header and the 16,330 B of the two cards. The source file is 5,947,248,864 B.
- Aggregate H0: 5.800923 bits.
- Per-layer H0: 5.773403 (blk 0) to 5.803492 (blk 13).
- Mode: code 0 in every layer, with a share of 3.979% to 4.041%.
- Aggregate histogram:
  - code 0: 21,594,050 (4.022%)
  - code 1: 13,889,784 (2.587%)
  - code 2: 2,732,039
  - code 32: 13,983,137 (bell peak)
  - code 62: 2,276,351
  - code 63: 2,390,313
  - The ±k pairs around 32 agree within 0.14%.
- Median |d| per layer: 1.61e-6 to 2.74e-6. No zero or non-finite `d`, and no constant rows.
- The README states the per-layer H0 as 5.7999..5.8029 and the mode share as 4.02-4.04%. The measured ranges above are authoritative; layer 0 is the slightly lower-entropy outlier.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- Ran `verify.sh` myself: exit 0 in about 54 s.
  - Inverse re-pack of all 32 samples into ql/qh planes, byte-equal to the source slices.
  - Literal llama.cpp loop on every 97th block.
  - Stats recomputed and manifest counts checked.
- Wrote my own stdlib GGUF header parser under `/tmp/autocollect/<id>/`. It reproduces the header end (757,971), the data start (757,984), the type census (226 Q6_K, 65 F32) and the per-role shapes. The offsets in `plan.tsv` agree with it.
- Wrote my own Q6_K decoder. On 402 random blocks in each of layers 0, 7, 15 and 31 it matches the stored samples with 0 mismatches.
- Dequantized weights (d·scale·(q−32)) on those blocks:
  - mean about 0, sd 1.92e-3 (blk 0), 2.55e-3 (blk 7), 2.80e-3 (blk 15), 3.67e-3 (blk 31)
  - kurtosis 3.4 to 16.8
  - This matches trained LLM projection weights.
- About 60% of 16-weight sub-blocks hold exactly one code 0, and about 38% hold none. That fits llama.cpp's scale fit mapping each sub-block's extreme to −32, with the imatrix scale search moving some extremes to code 1. The spikes are a native motif, not an artifact.
- Layers are not duplicates:
  - Positional code agreement between layers is 0.0197 to 0.0203, against 0.0197 expected by chance.
  - The 32 sample sha256 values are distinct.
- H1 is about H0 − 0.005. zlib-9 gives 0.729 to 0.733 and xz-6 0.738 to 0.742 on 2 MB prefixes. The material is high-entropy and near-iid.
- Rights:
  - Read the front matter of both downloaded cards.
  - Live Hub API probe: sha `61fd4167`, `gated: False`, license apache-2.0 for both repos.
  - Live HEAD: x-linked-size and x-linked-etag match the pins.
  - The scripts contain no credentials.
- Novelty:
  - `novelty.py --terms` finds no source overlap; the only term hit is `smollm2_135m_q8_gguf_weights`, a different model in Q8_0.
  - `novelty.py --url` crashed with "Invalid IPv6 URL" while parsing some existing manifest URL, which is a tool bug. I grepped `datasets/*/manifest.toml`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` instead and found no match on the bartowski Mistral repo.
  - `--type nn_quantized_integer_weights` finds only the stockfish i32 family.
- Homogeneity: one model, one quantizer, one role and one shape. Every sample count (32) is a full natural population for that role.
