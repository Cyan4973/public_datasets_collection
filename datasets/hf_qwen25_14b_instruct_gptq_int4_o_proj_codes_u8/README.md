# Qwen2.5-14B-Instruct-GPTQ-Int4 attention o_proj GPTQ int4 weight codes (uint8)

The official `Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4` checkpoint quantizes every linear
module of the 48 transformer layers with GPTQ (AutoGPTQ/Optimum packing, 4 bits,
`group_size` 128, `sym: true`, `desc_act: false`). Each module stores an I32 `qweight`
of shape `[in/8, out]` that packs eight 4-bit codes per word, plus F16 `scales`, I32
`qzeros` and I32 `g_idx`. This recipe collects the int4 codes of the attention output
projection `self_attn.o_proj` (5120 x 5120) for every second layer, one complete code
matrix per sample.

## Material

One series, `qwen25_14b_instruct_gptq_int4_o_proj_codes_u8`: 24 samples (layers
0, 2, ..., 46), each 26,214,400 uint8 values, 629,145,600 bytes in total.

- Value: the GPTQ code q in 0..15. The dequantized weight is
  `w = scale[k // 128, c] * (q - 8)`. The scales are not collected.
- Layout: a row-major `[out_features = 5120, in_features = 5120]` matrix, the
  `nn.Linear` weight orientation: `sample[c*5120 + k] = code(input k, output c)`.
  Each row is one output channel, and each run of 128 consecutive input features
  shares one scale.
- Files: `samples/<id>/<series>/layer_LL_self_attn_o_proj_codes.bin`. `samples.jsonl`
  also records `shape`, `axes`, `layer`, the source shard and byte range, the source
  and sample sha256, min/max, mode, mode share and H0.

### Why every second layer, and only o_proj

- All 48 o_proj matrices would be 1.26 GB, over the 1 GB cap. Taking every second
  layer gives 24 samples (629 MB). That is above the ~20-sample guidance, and the
  layers stay spread over the whole depth.
- One projection keeps the series to one regime: one tensor role, one shape, one
  quantizer configuration. q/k/v/gate/up/down are sibling regimes of the same
  quantizer and are not mixed in. The F16 scales, the constant qzeros and the trivial
  g_idx are not series. The qzeros and g_idx are fetched only to validate the
  quantizer convention.

## Decode

GPTQ packing (AutoGPTQ `pack`: `qweight[row] |= intweight[j] << (4*(j - i))`; dequant
unpack `(qweight >> [0,4,...,28]) & 0xF`):

- `qweight` is C-order `[640, 5120]` little-endian uint32.
- Nibble `i` (bits `4i..4i+3`, low first) of word `[r, c]` is the code of input
  feature `k = 8r + i`, output channel `c`.
- `build.sh` unpacks with byte translate tables: byte `j` of a word holds the codes of
  inputs `8r+2j` (low nibble) and `8r+2j+1` (high nibble). It then transposes to
  `[out, in]`.
- `verify.sh` re-unpacks every tensor by a separate path (`struct '<I'` and shifts)
  and compares column by column against the stored sample.
- `scripts/gptq_codes.py selftest` checks both unpackers against a synthetic GPTQ
  module with known codes, including a hand-checked word `0x76543210` -> codes 0..7.
  It also checks that degenerate inputs are rejected.

### Quantizer convention

- `qzeros` of the probed layer 0 is the constant word `0x77777777`. That is the
  legacy AutoGPTQ storage of `zero_point - 1 = 7` per nibble, so the effective zero
  is 8. The other symmetric GPTQ storage would be `0x88888888`.
- `download.sh` and `verify.sh` require `0x77777777` for every selected layer, and
  `g_idx == k // 128` (no act-order).
- The codes are emitted raw either way.

## What the values look like (full layer 0 probe)

| code | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 15 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| count (k) | 55 | 185 | 300 | 604 | 1125 | 1899 | 2888 | 3870 | 4355 | 3870 | 2888 | 1901 | 1127 | 605 | 300 | 241 |

- H0 is 3.415 bits per code. The mode is 8 with share 0.166, and the +/-k pairs
  around 8 match to 0.1%.
- Code 15 has about 4x the count of code 0. The symmetric 16-level grid (-8..+7
  around zero 8) clamps the positive tail into code 15.
- xz -6 compresses the first 4 MB of the unpacked matrix to 0.46 of its size.
  Order-0 entropy alone would give 3.415/8 = 0.43.

### Realized corpus (24 layers, build 2026-12-16)

| code | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 15 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| count (M) | 1.32 | 4.79 | 8.06 | 16.29 | 29.76 | 48.60 | 70.07 | 88.01 | 95.20 | 88.02 | 70.09 | 48.64 | 29.78 | 16.31 | 8.07 | 6.13 |

- Aggregate H0 is 3.471 bits. Per layer, H0 runs from 3.415 (layer 0) to 3.477,
  and the mode share of code 8 from 0.150 to 0.166. Layers 2..46 are close to one
  another (H0 3.468-3.477), and layer 0 is slightly more peaked.
- Over all layers, the largest +/-k pair deviation around 8 is 0.4%. Code 15 has
  about 4.6x the count of code 0.

## Provenance and license

- Repository: <https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4>,
  revision `08fdbde5eea15cd2aae884125fbfd604dec19818` (lastModified 2024-10-09),
  pinned in every URL. It is ungated (Hub API `gated: false`).
- `LICENSE`: Apache License, Version 2.0, January 2004 (11,343 bytes, sha256
  `832dd9e0...`). The model card front matter declares `license: apache-2.0` with
  `license_link` to that LICENSE. `download.sh` fetches both and greps them.
- Citation: Qwen Team, *Qwen2.5 Technical Report*, arXiv:2412.15115. Frantar et al.,
  *GPTQ*, ICLR 2023.

## Access path

1. `download.sh` runs the parser self-test. It then fetches `model.safetensors.index.json`,
   `LICENSE`, `README.md` and `config.json`, each pinned by size and sha256. It asserts
   the license text and `quantization_config` (gptq, bits 4, group_size 128, sym true,
   desc_act false).
2. It fetches the 8-byte length prefix and the JSON header of each of the three shards,
   using HTTP Range requests. Header lengths and hashes are pinned.
3. `gptq_codes.py plan` derives the absolute byte range of each o_proj
   `qweight`/`qzeros`/`g_idx` of layers 0, 2, ..., 46 from each shard's own header,
   not from the index. It checks dtype I32 and shapes `[640,5120]`, `[40,640]` and
   `[5120]`, and checks that each data section is contiguous and ends at the shard size.
4. Each tensor is fetched with one large range request. The download is resumable,
   requires HTTP 206, and backs off on 429. There is no `--max-time`; stalls are caught
   by `--speed-limit`/`--speed-time`.
5. Each tensor is checked semantically as it arrives. `validate` then writes
   per-tensor sha256 values to `downloaded_tensors.tsv`.

Download total: 317,521,920 tensor bytes plus about 330 KB of metadata and headers.

## Novelty and nearest families

- Existing 8-bit weight-code families: GGUF Q8_0 (`smollm2_135m_q8_gguf_weights`),
  BitNet ternary (`hf_bitnet_b158_2b4t_ternary_weights_i8`), gpt-oss MXFP4 E2M1
  codes (`hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8`) and E8M0 scales, and FP8
  E4M3 codes (pipeline).
- E2M1 codes are sign-magnitude, with a bimodal code space that flips between 0 and
  8 at the sign. GPTQ int4 codes are offset-binary on a uniform grid: one bell
  centred on 8 with a 16-value alphabet.
- The only other Qwen2.5 recipe, `hf_qwen25_7b_instruct_awq_group_scales_f16`,
  collects F16 AWQ scales of a different model, not weight codes.
- Strict v2 risk: the order-0 entropy (3.4 bits) is close to some census u8 columns.
  Separation has to come from the alphabet size and shape features. The breadth gate
  at build time decides this.
