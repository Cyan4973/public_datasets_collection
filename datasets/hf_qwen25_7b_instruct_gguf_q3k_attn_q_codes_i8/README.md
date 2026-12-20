# Qwen2.5-7B-Instruct GGUF q3_k_m Q3_K attn_q weight codes (int8)

Qwen's official `qwen2.5-7b-instruct-q3_k_m.gguf` (`general.file_type` 12 =
MOSTLY_Q3_K_M, arch `qwen2`, 28 blocks, no imatrix keys in the header) stores the
attention query projection of every transformer block as Q3_K "k-quant" super-blocks.
Each block covers 256 consecutive weights of one row in 110 bytes:

- a 1-bit high plane `hmask[32]`
- a 2-bit low plane `qs[64]`
- sixteen packed 6-bit sub-block scales `scales[12]`
- one f16 super-block scale `d`

This recipe collects the signed 3-bit codes (-4..3) of `blk.N.attn_q.weight`
(3584 x 3584) for all 28 blocks, one complete code matrix per sample.

## Material

There is one series, `qwen25_7b_instruct_q3k_attn_q_codes_i8`. It holds 28 samples
(blocks 0..27) of 12,845,056 int8 values each, 359,661,568 bytes in total.

- **Value:** the stored Q3_K code q in -4..3. The dequantized weight is
  `w = d * (scale6[sub] - 32) * q`. `d` and the sub-block scales are not collected.
- **Layout:** tensor element order with ne0 fastest. That is a row-major
  `[ne1 = 3584 output rows, ne0 = 3584 input columns]` matrix, the `nn.Linear` weight
  orientation. Each row spans 14 super-blocks, and each run of 16 codes shares one
  sub-block scale.
- **Files:** `samples/<id>/<series>/blk_NN_attn_q_q3k_codes.bin`. `samples.jsonl` also
  records `shape`, `axes`, `layer`, the absolute source byte range, the sha256 of the
  source slice and of the sample, min/max, mode, mode share, the share of code -4 and H0.

### Why only attn_q

- The type is asserted per tensor from the parsed header, not assumed from the mix.
  In this file every `attn_q`, `attn_k`, `ffn_gate`, `ffn_up` and the token embedding
  are type 11 (Q3_K). `attn_output` and most `attn_v`/`ffn_down` are Q4_K, and a few
  are Q5_K.
- One tensor role keeps the series to one regime: one shape, one quantizer, one
  weight statistic.
  - `attn_k` is Q3_K too, but with GQA it has only 512 output rows, so it is a
    different head regime.
  - `ffn_gate`/`ffn_up` have another shape and role.
  - These siblings are not bundled in, and no sibling projection is added to pad
    the recipe.
- All 28 layers fit well under the 1 GB cap (360 MB), so no layers are dropped.

## Decode

The decode follows `llama.cpp` `dequantize_row_q3_K`. The mask `m` starts at 1 and
shifts left after each of the 4 shift steps. It is **not** reset between the two
128-element halves: the first half uses `hmask` bits 0-3 and the second half bits 4-7.
`qs` advances 32 bytes per half, while `hm` stays at `hmask[0..31]`. For element
`e = 128n + 32j + l`:

```
q[e] = ((qs[32n + l] >> 2j) & 3) - (((hmask[l] >> (4n + j)) & 1) ? 0 : 4)
```

- `build.sh` gathers the hmask and qs planes of every block into long byte strings
  and combines them with big-integer masks. This takes about 0.15 s per tensor.
- `verify.sh` works in the inverse direction. It re-packs the stored codes into
  `hmask`/`qs` planes and compares them byte for byte with the source slice. It also
  runs a literal transcription of the llama.cpp C loop, including the `aux`/`kmask`
  scale unpack, on every 97th block.
- `scripts/q3k_codes.py selftest` builds synthetic GGUF headers (default alignment,
  `general.alignment = 64`, and a wrong attn_q type that must be rejected). It packs
  Q3_K blocks with a port of the `quantize_row_q3_K_ref` layout (hmask bit loop, qs
  packing, 6-bit scale packing), then checks:
  - the plan offsets
  - the literal decoder, including dequant values and the scale unpack
  - the fast unpacker and the re-packer
  - hand-checked blocks (all 3 gives hmask = qs = 0xFF; all -4 gives zeros)
  - the second-half hmask bit placement (element 133 maps to `hmask[5]` bit 4)
  - element order
  - rejection of degenerate input (constant codes, a missing -4, a non-finite d,
    a code of 4)
- Real probe: the complete `blk.0` and `blk.27` tensors were range-fetched during
  authoring. On all 50,176 blocks of each, the fast unpacker equals the literal
  reference decode, and the re-pack reproduces the source planes. An end-to-end
  build+verify of the two (in /tmp) passed, and a single flipped stored code was
  caught.

## What the values look like (probe: complete blk.0 and blk.27)

| code | -4 | -3 | -2 | -1 | 0 | 1 | 2 | 3 |
|---|---|---|---|---|---|---|---|---|
| blk.0 | 964,553 | 794,483 | 1,441,286 | 2,263,502 | 2,710,325 | 2,269,196 | 1,442,413 | 959,298 |
| blk.27 | 945,160 | 718,937 | 1,336,008 | 2,289,142 | 3,074,368 | 2,287,855 | 1,334,579 | 859,007 |

- All 8 codes are present. H0 is 2.873 bits for blk.0 and 2.830 for blk.27. The mode
  is 0, at 21.1% and 23.9%. Code -4 holds 7.5% and 7.4%, and there are no constant
  rows. Median |d| is 3.4e-4 and 2.4e-4, with no zero or non-finite `d`.
- Layers differ a lot: the first download run found blk.1 at H0 2.381 bits with mode 0
  at 46.8%. The per-tensor bounds were then loosened to anti-degeneracy limits only
  (H0 in [1.2, 2.995], mode share <= 0.80, -4 share in [0.0005, 0.30]).
- The ±1 and ±2 pairs match within 0.3%. Both tails pile up at the grid ends.
  llama.cpp's signed-scale fit (`make_q3_quants`, nmax 4) maps each 16-weight
  sub-block's largest-magnitude weight to -4, the grid's only unpaired level, and
  clamps the opposite tail at +3. In blk.0, -4 (7.5%) and +3 (7.5%) both exceed
  -3 (6.2%). This is a native motif of the format, not an artifact.
- Realized build, all 28 layers (359,661,568 codes): counts for -4..3 are
  [26,505,645, 20,235,464, 37,753,624, 63,842,178, 85,416,810, 63,863,244,
  37,773,657, 24,270,946]. That is -4 7.37%, -3 5.63%, 0 23.75% and +3 6.75%,
  with aggregate H0 2.834 bits. Per-layer H0 ranges from 2.381 (blk.1) to 2.873
  (blk.0). Every layer other than blk.1 lies in [2.786, 2.873].
- On the first 4 MB of blk.0, xz -6 gives 0.387 and zlib -9 gives 0.413.

## Provenance and license

- Repository: <https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF>, revision
  `bb5d59e06d9551d752d08b292a50eb208b07ab1f` (lastModified 2024-09-20), pinned in every
  URL. The repository is ungated (Hub API `gated: false`), and the release is
  official, from the Qwen organisation itself.
- License: the model card front matter declares `license: apache-2.0` and
  `license_link: .../blob/main/LICENSE` (Hub `cardData.license` = apache-2.0). The repo
  ships the Apache License 2.0 text as `LICENSE`. `download.sh` fetches both, pinned by
  size and sha256, and greps the license lines.
- Object: `qwen2.5-7b-instruct-q3_k_m.gguf`, 3,808,391,072 B, LFS sha256
  `a96b1617...1cca5e`. It is checked with a HEAD (`x-linked-size`, `x-linked-etag`)
  before any range is fetched. The whole-file hash cannot be recomputed from slices,
  so the header range is pinned by sha256 and per-slice sha256 values are recorded in
  `downloaded_tensors.tsv`.

## Access path

1. `download.sh` runs the self-test, then fetches the model card and LICENSE and
   greps them.
2. It HEADs the resolve URL and compares `x-linked-size` and `x-linked-etag` with the
   pinned values.
3. It fetches bytes 0-5,953,439 and checks their sha256. These are the GGUF header
   (26 KV pairs including the 152k-token vocabulary, and 339 tensor infos) plus the 7
   padding bytes up to the 32-aligned data start.
4. `q3k_codes.py plan` parses the header. It requires v3, `qwen2`, file_type 12, 28
   blocks, embedding_length 3584 and quantization_version 2. It also requires all 28
   `attn_q.weight` tensors to be type 11 with dims [3584,3584], and every tensor to be
   aligned and contiguous, with the data section ending exactly at the file size. It
   then prints the absolute byte ranges.
5. Each tensor is fetched with one range request of exactly 5,519,360 bytes. The
   request goes to the resolve URL with `-L` and requires HTTP 206. It resumes by
   appending further ranges to a `.part` file (curl `-C -` cannot be combined with
   `--range`), uses `--speed-limit 1024 --speed-time 120` and has no `--max-time`.
   Each slice is then semantically checked: 8 codes, H0, mode share, -4 share and
   finite `d`.
6. `validate` writes the per-slice sha256 values.

Download total: 154,542,080 tensor bytes, plus 5,953,440 header bytes and 17 KB of
license files (160,512,496 B).

## Novelty and nearest families

These are the existing 8-bit quantized-weight code families, from `datasets/`:

| recipe | format | symbols | H0 |
|---|---|---|---|
| `hf_bitnet_b158_2b4t_ternary_weights_i8` | ternary | 3 | |
| `hf_qwen25_14b_instruct_gptq_int4_o_proj_codes_u8` | GPTQ int4 | 16 | |
| `hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8` | MXFP4 E2M1 | 16 | about 3.9 bits |
| `hf_bartowski_mistral7b_v03_gguf_q6k_attn_output_codes_u8` | GGUF Q6_K | 64 | about 5.8 bits |
| `smollm2_135m_q8_gguf_weights` | GGUF Q8_0 | 256 | |
| `hf_deepseek_v3_0324_fp8_e4m3_shared_expert_down_proj_codes_u8` | FP8 | 256 | |

- No recipe, registry entry or ledger row uses Q3_K, q3_k_m or this file.
  `hf_qwen25_7b_instruct_awq_group_scales_f16` uses the same base model, but from a
  different repository (AWQ), a different quantity (f16 group scales) and another
  width.
- This recipe has an 8-symbol alphabet at H0 ≈ 2.4-2.9 bits depending on the layer, between ternary and the
  16-level codes. It also has a Q3_K-specific shape: the unpaired -4 and the clamped
  +3 both collect the tails.
- This is new content in a known modality (quantized NN weights), not a new modality.
  It is closest in spirit to the accepted Q6_K GGUF recipe: same container, a
  different k-quant format and a different model.
- Strict v2 decides at build time. If it returns WEAK against an int4/ternary/Q6_K
  family, the rejection stands and the recipe is not padded with sibling projections.
