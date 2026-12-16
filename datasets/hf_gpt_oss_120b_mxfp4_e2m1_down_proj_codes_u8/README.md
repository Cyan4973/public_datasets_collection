# gpt-oss-120b MXFP4 FP4 (E2M1) Element Codes of MoE Expert down_proj Matrices (uint8)

OpenAI's official `openai/gpt-oss-120b` checkpoint stores every MoE expert MLP weight in
OCP Microscaling MXFP4. Each weight is a 4-bit FP4 E2M1 code. Two codes are packed per byte in
the `U8` tensor `model.layers.L.mlp.experts.<proj>_blocks`, and each block of 32 codes along
the input dimension shares one UE8M0 scale byte. This recipe collects the **FP4 element
codes** of complete expert `down_proj` matrices, unpacked to one `uint8` per code (0..15). It
does not dequantize them.

## Material

| series | source tensor | per sample | samples | bytes |
|---|---|---|---|---|
| `gpt_oss_120b_down_proj_fp4_e2m1_codes_u8` | `model.layers.L.mlp.experts.down_proj_blocks[e]`, U8 `[128, 2880, 90, 16]` | `[2880 output rows, 2880 input features]` = 8,294,400 codes | 72 | 597,196,800 |

- Selection: experts `e ∈ {0, 64}` in every one of the 36 layers. The fixed rule takes the first
  expert of each half of the 128-expert index range and uses the same indices in every layer.
  Expert indices have no ordering meaning, since the router learns them. Two experts per layer
  give 72 samples and stay well under 1 GB. All 128 experts would be 4.2 GB.
- One natural record = one expert's complete down-projection matrix. It is the contiguous
  4,147,200-byte slice `[e]` of the layer tensor, so nothing is tiled or concatenated.
- Code meaning: bit 3 is the sign, and bits 0-2 index the magnitudes {0, 0.5, 1, 1.5, 2, 3, 4, 6}.
  So 0..7 are positive and 8..15 negative (8 = −0). The weight is
  `FP4_VALUES[code] · 2^(scale−127)`, and the scales are not collected here.
- Only `down_proj` is collected. `gate_up_proj` is a statistically similar sibling projection,
  and the scales and biases are other quantities. None of them is fetched.

## Unpacking (nibble order)

Byte `j` of a slice yields code `2j = byte & 0x0F` and code `2j+1 = byte >> 4`. This is the
element order of both reference dequantizers:

- `openai/gpt-oss` @ `277020131d524f06bed5f66b694a92ed7f6e5224`, `gpt_oss/torch/weights.py`
  L107-112: `idx_lo = (blk & 0x0F)`, `idx_hi = (blk >> 4)`, `sub[:, 0::2] = lut[idx_lo]`,
  `sub[:, 1::2] = lut[idx_hi]`.
- `huggingface/transformers` @ `059605b4f0cd63075dc74f1af32c2744a5685e0e`,
  `src/transformers/integrations/mxfp4.py` L274-280: the same rule.

The output is a row-major `[2880, 2880]` matrix in the checkpoint's own order: output row
(hidden, 2880), then input feature (intermediate, 2880 = 90 blocks × 32). The self-test
(`scripts/gptoss120b_fp4.py selftest`, run at the start of `build.sh`) checks hand-made
bytes (`0x2F → [15, 2]`, `0x80 → [0, 8]`). It also compares against a transcription of the
reference LUT dequantizer on random bytes, then exercises header parsing and slicing on a
synthetic safetensors file and the degeneracy checks on synthetic full-size slices.

## What the values look like (probe, before download)

Three windows (two 1M-code windows and one complete expert matrix, layer 35 expert 64):

| code | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|---|
| share (+) | .059 | .081 | .101 | .057 | .083 | .061 | .043 | .015 |
| share (−, code+8) | .059 | .081 | .101 | .057 | .084 | .061 | .043 | .015 |

- The histogram is a mirrored, non-monotone comb: code 2 (|w| = 1) leads, code 3 (1.5) dips,
  and code 4 (2) rises again. This is the E2M1 lattice spacing (step 0.5 below 2, step 1 to 4,
  then 6) under a per-block scale chosen so the block maximum maps to 4 or 6.
- H0 ≈ 3.87 bits/code, positive share 0.500, and the largest ± pair deviation is 0.013. No
  constant rows. The largest single-code share is about 10%, far below the 80% fill
  threshold.
- Realized per-sample statistics are written to `filtered/<id>/ingest_stats.json` and to the
  index (`modal_share`, `positive_share`, `h0_bits`).

## Provenance and license

- Repository: <https://huggingface.co/openai/gpt-oss-120b>, revision
  `b5c939de8f754692c1647ca79fbf85e8c1e70f8a`, pinned in every URL. Ungated (Hub API
  `gated: false`, `cardData.license: apache-2.0`).
- `LICENSE`: Apache License, Version 2.0, January 2004 (11,357 bytes, sha256 `58d1e17f…`, the
  same file as gpt-oss-20b). The model card front matter declares `license: apache-2.0`.
  `download.sh` fetches both files and greps them.
- `USAGE_POLICY` (201 bytes): "By using OpenAI gpt-oss-120b, you agree to comply with all
  applicable law." It adds no further restriction.
- Citation: OpenAI, *gpt-oss-120b & gpt-oss-20b Model Card*, arXiv:2508.10925.

## Access path

1. Fetch `model.safetensors.index.json`, `LICENSE`, `README.md`, `USAGE_POLICY` and
   `config.json`, each pinned by size and sha256.
2. Range-GET the 8-byte prefix and the JSON header of all 15 shards. Header lengths and
   sha256 values are pinned.
3. `gptoss120b_fp4.py plan` checks index/header agreement and that each header's data section
   is contiguous and ends exactly at the pinned shard size. It requires 36 `down_proj_blocks`
   tensors (one per layer) with dtype `U8`, shape `[128, 2880, 90, 16]`, and companion scales
   `[128, 2880, 90]`. It then emits `base = 8 + N + data_offsets[0] + e·4,147,200` for
   e ∈ {0, 64}.
4. For each slice, range-GET exactly 4,147,200 bytes. The `resolve/` URL 302s to the HF Xet
   CAS bridge, which honours Range. A response must be HTTP 206; a 200 (whole shard, ≥4 GB) is
   refused by `--max-filesize`. Interrupted ranges resume by appending to `.part`.
5. Semantic check per slice: unpack to 8,294,400 codes and require all 16 codes, max share
   ≤ 0.25, positive share in [0.45, 0.55], every (m, m+8) pair within 15%, and ≤ 1% constant
   rows. `validate` then writes `downloaded_slices.tsv` with per-slice sha256.

Expected download: 298,598,400 slice bytes + 77,440 header bytes + 75,269 metadata bytes =
298,751,109 bytes.

## Build and verify

- `build.sh` runs the self-test and re-runs the plan checks. It compares each packed slice
  with its recorded sha256, unpacks it, re-applies the degeneracy checks, and writes
  `samples/<id>/gpt_oss_120b_down_proj_fp4_e2m1_codes_u8/layer_LL_expert_EEE.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-derives the slice set from the index and headers. It re-packs each sample
  through a separate code path, a big-integer identity
  `int(packed) == int(codes[0::2]) + (int(codes[1::2]) << 4)` that is valid because every
  code is < 16. It spot-checks the nibble order with scalar code, recomputes the statistics,
  rejects duplicates, and checks the manifest `sample_count` / `total_size_bytes`.

## Novelty and caveats

- `novelty.py --terms e2m1 mxfp4 gpt-oss fp4` matches only
  `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8` and its two downstream scale families. That
  recipe keeps only the E8M0 exponents of the **20b** checkpoint and never downloads
  `*_blocks`. This recipe uses a different checkpoint (120b, revision `b5c939de`, 15 shards)
  and a different tensor, the FP4 element codes, so it is not a column slice of an
  already-ingested file. Kind: new quantity in a known modality (NN checkpoint tensors). It
  is not a new modality.
- Other 8-bit NN weight material: BitNet ternary {−1, 0, +1} int8, SmolLM2 Q8_0 int8, and the
  rejected Whisper QUInt8 per-tensor codes. The Whisper codes were rejected as bell-shaped
  near-noise bytes too close to Parkes UWL search-mode data. FP4 codes are also close to
  i.i.d. (the scout measured H1 ≈ H0, 3.86 vs 3.88 bits), but they use a 16-symbol mirrored
  comb alphabet, not a 256-level bell. Strict v2 may still place this family near other
  near-i.i.d. low-cardinality u8 families. If the gate returns WEAK, that is the honest
  outcome. The codes are not repacked or reinterpreted to dodge it.
- Experts within a layer share one generation process (same format, same projection, same
  training), so pooling 72 expert matrices in one series is homogeneous. They are samples of
  one series, not sibling series.
- Codes 0 and 8 (+0 and −0) are both about 5.9% frequent. The quantizer keeps the sign of
  values that round to zero, so the two zero codes are not a fill value.

## Status

Authored 2026-12-16. Not yet downloaded or built.
