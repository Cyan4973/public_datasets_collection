# NVIDIA Qwen3.6-35B-A3B-NVFP4: FP8 E4M3 block-scale codes of the MoE expert down_proj matrices (uint8)

Native FP8 E4M3 NVFP4 block-scale codes taken from NVIDIA's official
ModelOpt checkpoint of Qwen3.6-35B-A3B. NVFP4 stores each weight as an FP4
(E2M1) nibble. Each run of 16 consecutive nibbles along the input dimension
shares one FP8 E4M3 scale code, and a per-tensor FP32 `weight_scale_2` sits
on top:

```
w = e2m1(nibble) * e4m3(code) * weight_scale_2
e4m3(c): e = (c >> 3) & 15, m = c & 7
         e > 0 : (1 + m/8) * 2^(e-7)
         e = 0 : (m/8) * 2^-6            (0x7F / 0xFF = NaN, no infinities)
```

This recipe collects only the `code` bytes, byte-exact. It covers one tensor
role: the routed-expert `down_proj.weight_scale`, dtype `F8_E4M3`, shape
`[2048 output rows, 32 blocks]`, 65,536 codes per expert.

ModelOpt sets `weight_scale_2 = amax / (6 * 448)`. So the codes are block
magnitudes relative to each tensor's maximum, and the largest block of every
tensor lands at or near 448.0 (code 126). `weight_scale_2` is not applied and
not emitted.

- Source: https://huggingface.co/nvidia/Qwen3.6-35B-A3B-NVFP4 at revision
  `1355db6a052410cfd62085d94b58866fd0f2c3c5`. ModelOpt 0.44.0, `W4A16_NVFP4`,
  `group_size` 16 for every `mlp.experts` module.
- License: Apache-2.0. The model card front matter says
  `license: apache-2.0`, and its Terms of Use say "governed by the Apache
  license 2.0", linking the base model's LICENSE. That LICENSE is the
  Apache 2.0 text, fetched from `Qwen/Qwen3.6-35B-A3B` at a pinned revision.
  The repo is not gated.
- Scope: experts 0, 8, ..., 248 (every 8th of 256, numeric order) of all 40
  layers. That makes 1,280 samples, 83,886,080 bytes, one series.
- Sample order and naming: `layer_LL_expert_EEE.bin`, sorted by layer, then
  expert.

## Why these tensors only

- **gate_proj / up_proj scales** (`[512,128]`) are excluded. Their block
  geometry is different, and gate_proj of layer 0 expert 0 had 55% exact-zero
  blocks in the probe, which is a different regime.
- **Shared-expert NVFP4 scales** and the **FP8 per-tensor scales** of the
  attention projections are excluded too. The same goes for the
  `weight_scale_2` / `input_scale` scalars and every weight payload.
- **The other 7/8 of the experts** belong to the same regime and are not
  needed for volume (the full population would be 10,240 tensors, 671 MB).

## Observed statistics (realized build, 1,280 tensors)

- Codes span 34..126 overall, with 67 distinct values. The modal code is 113,
  at a 10.8% share, and pooled H0 is 4.33 bits.
- Per tensor: 23-63 distinct codes, H0 3.45-4.13 bits, minimum code 34-104.
  Every tensor reaches 126 (the amax block).
- No sign-bit codes, no NaN, no zero codes (no all-zero blocks).
- The distribution is unimodal and shifts with the layer: early layers have
  a wider, lower tail. Codes are row-correlated, because output rows share a
  magnitude.
- zlsim Strict v2 (`zlsim.py gate`): verdict OK, own trained ratio 2.20x.
  The nearest family is `mast_fuse_fuv_ttag_raw_pha_u8` at fdist 0.208
  (threshold 0.15). Next come `ud_deprel_u8` (0.258),
  `hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8` (0.301) and
  `ena_fastq_phred_u8` (0.334). Neither gpt-oss E8M0 scale series appears
  among the nearest neighbours.

## Pipeline

1. `download.sh` fetches the pinned card, base LICENSE, config,
   hf_quant_config and index.json, each checked for size and sha256. It
   asserts `license: apache-2.0`, the Apache 2.0 text, and NVFP4/group 16 on
   all 40 expert layers. It then range-GETs the three safetensors headers
   (lengths and JSON sha256 are pinned) and builds the plan
   (`scripts/nvfp4_scales.py plan`). The plan checks:
   - header contiguity, ending at the exact shard size;
   - index/header agreement;
   - the full 40x256 population;
   - dtype/shape of each tensor, plus its companions `weight` U8 `[2048,256]`
     and `weight_scale_2` F32 scalar.

   Next, 1,280 range GETs of 64 KiB each. Every response must be HTTP 206 and
   exactly 65,536 bytes, and `--max-filesize` refuses a 200 full-shard reply.
   Expect about 1 s per request, so roughly 20-25 min in total.

   Finally `validate` rejects and deletes any tensor that has sign-bit codes,
   NaN codes, max code < 112, fewer than 8 distinct codes, or modal share
   > 0.60. Per-tensor sha256 values are written to `downloaded_tensors.tsv`.
   They must match `scripts/pinned_tensor_sha256.tsv` (1,280 hashes, made
   with `nvfp4_scales.py pin` from the first realized download on
   2026-12-16). validate, build and verify all require that table.
2. `build.sh` writes each tensor verbatim as a uint8 sample, plus
   `samples.jsonl` with the layer, expert, source byte range, sha256 and code
   stats. Aggregate and per-tensor stats go to
   `filtered/<id>/ingest_stats.json`.
3. `verify.sh` re-derives the tensor set from the raw headers alone (no
   index) and byte-compares every sample against its downloaded range. It
   recomputes the stats a different way, rejects degenerate tensors, and
   checks the manifest counts.

`python3 -I scripts/nvfp4_scales.py selftest --out /tmp/x.safetensors`
exercises the header parser, offset slicing, stats checks, and the E4M3
decode reference points (0x7E=448, 0x38=1, 0x01=2^-9, 0x7F=NaN) on a
synthetic safetensors file.

## Notes and caveats

- The E4M3 bytes are declared `uint` 8-bit codes, because the corpus has no
  float8 numeric kind. The sign bit is always 0, so the code order is
  monotone in value.
- Nearest existing family: `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8`.
  That one holds E8M0 power-of-two exponents per 32 elements with no
  mantissa, about 10-20 distinct codes per tensor, and absolute scale. Here
  the scales are E4M3 with 3 mantissa bits per 16 elements, under a
  second-level per-tensor scale. It is the same broad kind of material (HF
  quantization metadata) but a different representation and value process.
