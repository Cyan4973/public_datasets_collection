# gpt-oss-120b MXFP4 FP4 (E2M1) down_proj weight codes uint8 development

## Outcome

Accepted `hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8`. It holds the native 4-bit FP4 E2M1 element codes of complete MoE expert down-projection matrices from the official OpenAI gpt-oss-120b MXFP4 checkpoint, unpacked to one uint8 per code.

This family is distinct from the accepted `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8`:
- That recipe keeps only the UE8M0 per-32-element scale exponents of the **20b** checkpoint and never fetches the `*_blocks` payloads.
- This recipe collects the FP4 element codes (the `*_blocks` tensors) of a different checkpoint (120b, revision `b5c939de`, 15 shards), and never fetches scales.

No FP4, NF4, GPTQ or Q4 weight-code family exists locally or downstream.

## Source and rights

- Source: `openai/gpt-oss-120b` on Hugging Face, revision `b5c939de8f754692c1647ca79fbf85e8c1e70f8a`, pinned in every URL. The repo is ungated.
- License: the Apache License 2.0 file is pinned (11,357 bytes, sha256 `58d1e17ffe5109a7ae296caafcadfdbe6a7d176f0bc4ab01e12a689b0499d8bd`). The model card front matter says `license: apache-2.0`.
- `USAGE_POLICY` (201 bytes) only asks users to comply with applicable law.
- `download.sh` pins the index, LICENSE, model card, USAGE_POLICY and config by size and sha256, and greps the license text.
- Access is anonymous curl with no credentials. The data are model parameters only, with no personal data.

## Shape and conversion

- Natural record: one expert's complete `down_proj` matrix. That is the contiguous 4,147,200-byte slice `[e]` of `model.layers.L.mlp.experts.down_proj_blocks` (U8 `[128, 2880, 90, 16]`).
- Each slice is byte-range fetched (HTTP 206) at `8 + N + data_offsets[0] + e*4,147,200`. The 15 header lengths, header sha256 values and shard sizes are pinned.
- Selection: experts {0, 64} of every one of the 36 layers. This is a fixed index rule; expert indices have no ordering meaning. All 128 experts would be about 4.2 GB, over the 1 GB cap.
- Unpack: code 2j = byte & 0x0F, code 2j+1 = byte >> 4. This matches `openai/gpt-oss@27702013 gpt_oss/torch/weights.py`: `sub[:,0::2] = lut[idx_lo]; sub[:,1::2] = lut[idx_hi]`.
- Output: a row-major `[2880 output_row, 2880 input_feature]` uint8 array.
- Nothing is dequantized or remapped. Scales, gate_up_proj, biases and bf16 tensors are never fetched.

## Accepted output

- Primary series: `gpt_oss_120b_down_proj_fp4_e2m1_codes_u8` (uint8, codes 0..15)
- Samples: 72 (36 layers x 2 experts)
- Values per sample: 8,294,400 (all samples equal, so the median is also 8,294,400)
- Primary values: 597,196,800
- Primary bytes: 597,196,800
- Download on disk: 298,776,653 bytes (298,598,400 slice bytes plus headers and metadata)
- Pooled code shares (+ codes 0-7):

  | code | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
  |---|---|---|---|---|---|---|---|---|
  | share | .0634 | .0854 | .1032 | .0560 | .0807 | .0567 | .0401 | .0145 |

  Codes 8-15 mirror these within 0.0001.
- Pooled H0: 3.8578 bits
- Per sample: H0 3.7311-3.8757 bits, modal share 0.0976-0.1131 (modal code 2 or 10), positive share 0.4997-0.5008
- 72 distinct sha256 values
- Strict v2: verdict OK. best_bf 2.0655, top op `zl.tokenize_numeric`, gap_pct -0.0. Nearest family is `tr_ood:fuse_1a_ttag_raw_pha_u8`: fdist 0.2017, d_bf 0.0949, c_top3 0.0955, not a clone. The redundant, sibling-clone, fill and interleave lists are all empty.

## Judge checks

- **Gate:** `gate.py` re-run gives PASS with no warnings.
- **Verify:** `bash verify.sh` re-run gives `verify ok: 72 samples, 597196800 bytes` in about 6.7 s. It re-derives the slice set from the pinned index and headers, re-packs through big-integer arithmetic against the downloaded packed slices, spot-checks the nibble order, recomputes the statistics, rejects duplicates, and checks the manifest totals.
- **Self-test:** the synthetic nibble-order, LUT and header self-test passed in `build.latest.log`. `build.sh` reads only `.data/downloads`.
- **Nibble order:** I fetched the reference `weights.py` at the cited commit and confirmed `idx_lo = blk & 0x0F` goes to even columns and `idx_hi = blk >> 4` to odd columns.
- **Bytes:** I inspected 6 samples (layers 0, 17, 35 x experts 0, 64) with stdlib Python:
  - All 16 codes are present, and the histograms are sign-mirrored combs.
  - Every 32-code block (259,200 per sample) peaks at magnitude code 6 (4.0) or 7 (6.0). This is the MXFP4 block-scale signature and confirms the block alignment.
  - Lag-1, 2, 32 and 2880 autocorrelation of the dequantized values is within 0.005, so the codes are near i.i.d.
  - Code agreement between experts and between layers is 0.073, against 0.0727 for independent codes. There are no duplicate rows, so no samples are near-duplicates.
- **Rights:** I opened the downloaded LICENSE (Apache 2.0, sha256 matches), the model card front matter (`license: apache-2.0`) and USAGE_POLICY. The scripts contain no tokens.
- **Novelty:**
  - `novelty.py --url/--terms` (gpt-oss, mxfp4, e2m1, fp4, nf4, gptq, awq, q4, nibble, int4) finds only the gpt-oss-20b scales recipe, the AWQ f16 scales, BitNet ternary, and Voyager 4-bit waveform codes.
  - `--type nn_weights` finds 7 families, none of them FP4 codes.
  - Labeled `new_quantity`, not new modality.
- **Cosmetic:** the README `## Status` line still reads "Not yet downloaded or built". It should be updated to the built and verified state. This does not affect the data.
