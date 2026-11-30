# Qwen2.5-7B-Instruct-AWQ Per-Group Dequantization Scales (IEEE float16)

The official `Qwen/Qwen2.5-7B-Instruct-AWQ` checkpoint quantizes every linear module
of the 28 transformer layers with AWQ (GEMM layout, 4 bits, `group_size` 128,
zero point). Each module stores packed int32 `qweight` and `qzeros` tensors and an F16
`scales` tensor, shaped `[in_features/128, out_features]`, that holds one
dequantization multiplier per group of 128 input weights per output channel
(`w = (q - z) * scale`). This recipe collects all 196 `.scales` tensors verbatim,
one sample per tensor. It never downloads the packed weights.

## Material

One series, `qwen25_7b_instruct_awq_group_scales_f16`: 196 samples, 50,978,816 values,
101,957,632 bytes.

| module | `.scales` shape `[in/128, out]` | values per tensor | tensors |
|---|---|---|---|
| `mlp.down_proj` | `[148, 3584]` | 530,432 | 28 |
| `mlp.gate_proj` | `[28, 18944]` | 530,432 | 28 |
| `mlp.up_proj` | `[28, 18944]` | 530,432 | 28 |
| `self_attn.q_proj` | `[28, 3584]` | 100,352 | 28 |
| `self_attn.o_proj` | `[28, 3584]` | 100,352 | 28 |
| `self_attn.k_proj` | `[28, 512]` | 14,336 | 28 |
| `self_attn.v_proj` | `[28, 512]` | 14,336 | 28 |

Samples are written as `samples/<id>/<series>/layer_LL_<module>.bin`, in the native
C order `(input_group, output_channel)`, as little-endian IEEE binary16.
`samples.jsonl` carries `shape`, `axes`, `layer`, `module`, the source byte range,
the sha256, and the min and max decoded from the stored f16.

All module types form one series. They hold the same quantity (AWQ per-group scale),
produced by one quantizer run of one checkpoint and stored in one dtype; only the
shapes differ. The screener suggested splitting `down_proj` off only if the zlsim
breadth gate shows it differs strongly. The gate passed the combined series as
non-redundant (see below), so no split was made.

## What the values look like (probe of layer 0, all 7 modules)

| module | min | median | max | distinct f16 | modal share |
|---|---|---|---|---|---|
| down_proj | 0.00126 | 0.00340 | 0.0505 | 2,973 | 0.0024 |
| gate_proj | 0.000133 | 0.00519 | 0.152 | 7,006 | 0.0023 |
| up_proj | 0.000327 | 0.00684 | 0.0646 | 4,485 | 0.0019 |
| q_proj | 0.00111 | 0.00481 | 0.0932 | 3,661 | 0.0022 |
| o_proj | 0.000917 | 0.00371 | 0.0300 | 2,999 | 0.0031 |
| k_proj | 0.00141 | 0.00690 | 0.0351 | 2,227 | 0.0023 |
| v_proj | 0.00110 | 0.00215 | 0.0130 | 1,375 | 0.0049 |

All values are strictly positive with the sign bit at 0, and there are no subnormals in
layer 0. The high bytes span only 15 to 40 distinct values per tensor (a narrow exponent
band). On these tensors, lzma reaches 0.67 to 0.74 of the raw size.

Realized whole-checkpoint statistics, all 196 tensors (`filtered/<id>/ingest_stats.json`):

- The values run from 5.14e-5 to 2.3125. Every value is strictly positive and finite,
  with the sign bit at 0. The extremes all sit in layer 1: `q_proj` reaches 2.31 and
  `k_proj` 0.56, both outliers, while every other module stays at or below 0.28.
- 14 distinct subnormal f16 patterns occur, all in layer 1 `gate_proj`/`up_proj`.
- Each tensor has 1,312 to 8,599 distinct values. The modal share ranges from 0.0011
  to 0.0061, order-0 entropy from 9.6 to 12.0 bits per value, and no input-group row
  is constant.
- Per module, the min..max ranges are: down 5.5e-4..0.278, gate 5.1e-5..0.152,
  up 5.3e-5..0.261, q 4.7e-4..2.31, k 5.1e-4..0.562, v 9.6e-4..0.136,
  o 7.8e-4..0.099.

## Provenance and license

- Repository: <https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-AWQ>, revision
  `b25037543e9394b818fdfca67ab2a00ecc7dd641` (lastModified 2024-10-09), pinned in
  every URL. Ungated (Hub API `gated: false`).
- `LICENSE`: Apache License, Version 2.0, January 2004 (11,343 bytes, sha256
  `832dd9e0...`). The model card front matter declares `license: apache-2.0` and
  `license_link` points to that LICENSE. `download.sh` fetches both files and greps them.
- Citation: Qwen Team, *Qwen2.5 Technical Report*, arXiv:2412.15115, and Lin et al.,
  *AWQ*, MLSys 2024.

## Access path

1. `download.sh` fetches `model.safetensors.index.json`, `LICENSE`, `README.md` and
   `config.json`, each pinned by size and sha256. It requires
   `quant_method: awq` and `group_size: 128`.
2. It range-GETs the 8-byte prefix and the JSON header of both shards. The header
   lengths (70,456 / 11,896) and the header sha256 values are pinned.
3. `awq_scales.py plan` runs the following checks:
   - the index and the headers agree;
   - each data section is contiguous and ends exactly at the shard's LFS size
     (3,996,422,976 / 1,574,406,784);
   - there are exactly 196 `.scales` tensors (168 in shard 1 for layers 0-23,
     28 in shard 2 for layers 24-27), one per layer and module;
   - each has dtype F16, the shape `[in/128, out]` from the table, and a byte length
     of `prod(shape)*2`;
   - the companion tensors are `qweight` I32 `[in, out/8]` and `qzeros` I32
     `[in/128, out/8]`, which confirms the axis interpretation.
4. For each tensor it range-GETs bytes `8+N+off0 .. 8+N+off1-1` of the shard.
   - The request always goes to the `resolve/` URL with `curl -L`. That URL answers
     302 to a signed, expiring Xet CDN URL, which is never cached.
   - Every response must be HTTP 206.
   - A 200 (the full shard) is refused by `--max-filesize`.
   - Partial ranges resume by appending.
5. Each tensor is checked semantically:
   - strictly positive and finite: sign bit 0, no zero, inf or NaN;
   - max at most 64;
   - at least 256 distinct values;
   - modal share at most 0.10;
   - no constant input-group row.

   `downloaded_tensors.tsv` records the per-tensor sha256 values.

Expected download: 101,957,632 tensor bytes plus about 164 kB of metadata and headers
(about 102.1 MB in total). That is 1.8% of the 5.57 GB checkpoint.

## Build and verify

- `build.sh` re-runs the plan checks and compares each tensor with the sha256 from the
  download. It writes the bytes unchanged and creates `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs these checks:
  - It re-derives the tensor set from the index and the raw headers.
  - It compares every sample byte for byte with its downloaded range.
  - It decodes binary16 bit patterns by hand (`int.from_bytes` + `ldexp`, not
    `struct '<e'`) and rejects any sign bit, zero, inf or NaN.
  - It recomputes min and max from the stored f16 and compares them exactly with the
    index.
  - It re-checks the distinct-value count and modal share, constant rows, duplicate
    samples, and the manifest `sample_count`/`total_size_bytes`.
- `scripts/awq_scales.py selftest` runs these tests:
  - header parsing, contiguity and slicing on a synthetic AWQ-like safetensors file;
  - agreement of the hand decoder with `struct '<e'` on all 65,536 bit patterns;
  - the order of bit patterns matches the order of values for positive halves;
  - rejection of negative, zero, inf and NaN values and of constant rows.

  An end-to-end dry run in which the real layer-0 tensors are combined with synthetic
  tensors for the other layers passed `validate`, `build` and `verify`.

## Novelty and caveats

- `novelty.py --terms awq Qwen2.5-7B-Instruct-AWQ gptq` finds no recipe, registry or
  downstream match.
  - The only other quantization-scale family is
    `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8` (8-bit power-of-two exponents).
  - The local 16-bit NN material consists of plain weights
    (`hf_smolllm2_135m_safetensors_f16`, zero-centred Gaussian) and activations
    (`hf_tdig_evo2_..._f16`, `hf_uq_gemma4_..._f16`, and the Qwen2.5-Math bf16
    hidden states from a different repository).
  - These scales are strictly positive, log-normal-like and confined to a narrow
    exponent band.
- The quantity is new; the modality (NN checkpoint tensors) is not.
- `zlsim.py gate` (build phase, 2026-11-30) returned verdict OK, redundant=false, for
  the single series. The nearest feature neighbours are all at a percentile distance
  of 0.057 or more:
  - `ign_lidarhd_intensity_u16`: distance 0.057, loss 0.006;
  - `sarscov2_tem_projection_i16`: distance 0.061, loss 0.064 (downstream) and
    0.012 (local);
  - downstream `smollm_mlp_gate` / `smollm_embed`: distance about 0.097 and 0.098.

  Some neighbours have a small compression loss, but none is also within the
  distance threshold. The `down_proj` split was therefore not pursued.
- `representation_class` is `native_numeric`, although the screener suggested
  `derived_operational_numeric`. The values are computed by the quantizer, but the
  bytes are the checkpoint's own typed F16 payload, copied unchanged. This follows the
  accepted gpt-oss E8M0 scale family.
- The scope is one model. Other official Qwen2.5 AWQ sizes would be separate
  checkpoints and are not mixed in.

## Status

Authored 2026-11-30. Awaiting the driver's download run.
