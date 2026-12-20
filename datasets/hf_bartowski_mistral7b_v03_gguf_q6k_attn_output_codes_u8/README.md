# Mistral-7B-Instruct-v0.3 GGUF Q6_K attn_output weight codes (uint8)

bartowski's `Mistral-7B-Instruct-v0.3-Q6_K.gguf` (llama.cpp release b2965, imatrix
calibration, `general.file_type` 18 = MOSTLY_Q6_K) stores every 2-D weight of the
32 transformer blocks as Q6_K "k-quant" super-blocks. Each block covers 256
consecutive weights of one row in 210 bytes: a 4-bit plane `ql[128]`, a 2-bit plane
`qh[64]`, sixteen int8 sub-block scales and one f16 super-block scale `d`. This recipe
collects the 6-bit codes (0..63) of the attention output projection
`blk.N.attn_output.weight` (4096 x 4096) of all 32 blocks, one complete code matrix per
sample.

## Material

One series, `mistral7b_v03_q6k_attn_output_codes_u8`: 32 samples (blocks 0..31), each
16,777,216 uint8 values, 536,870,912 bytes in total.

- Value: the stored Q6_K code q in 0..63. The dequantized weight is
  `w = d * scale[sub] * (q - 32)`. `d` and the sub-block scales are not collected.
- Layout: tensor element order with ne0 fastest, i.e. a row-major
  `[ne1 = 4096 output rows, ne0 = 4096 input columns]` matrix, the `nn.Linear` weight
  orientation. Each row spans 16 super-blocks; each run of 16 codes shares one
  sub-block scale.
- Files: `samples/<id>/<series>/blk_NN_attn_output_q6k_codes.bin`. `samples.jsonl`
  also records `shape`, `axes`, `layer`, the absolute source byte range, the source
  slice and sample sha256, min/max, mode, mode share and H0.

### Why only attn_output

- One tensor role keeps the series to one regime: one shape, one quantizer, one
  imatrix-weighted statistic. q/k/v and ffn tensors are sibling regimes of the same
  quantizer (ffn has another shape too) and are not mixed in. The Q5_K files of the
  same repository are a different format and are not used.
- All 32 layers fit well under the 1 GB cap (537 MB), so no layer subsampling.

## Decode

`llama.cpp` `dequantize_row_q6_K`, per 128-weight half `h` (ql advances by 64, qh by 32),
`l = 0..31`:

```
q[l]    = (ql[l]    & 15) | (((qh[l] >> 0) & 3) << 4)
q[l+32] = (ql[l+32] & 15) | (((qh[l] >> 2) & 3) << 4)
q[l+64] = (ql[l]    >> 4) | (((qh[l] >> 4) & 3) << 4)
q[l+96] = (ql[l+32] >> 4) | (((qh[l] >> 6) & 3) << 4)
```

- `build.sh` gathers the four 32-byte sub-planes of every block into long byte strings
  and combines them with big-integer masks (fast path, ~0.05 s per 10k blocks).
- `verify.sh` works in the inverse direction: it re-packs the stored codes into
  `ql`/`qh` planes and compares them byte for byte with the source slice. It also runs a
  literal transcription of the llama.cpp loop on every 97th block.
- `scripts/q6k_codes.py selftest` builds synthetic GGUF headers (default alignment and
  `general.alignment = 64`) and Q6_K blocks with a reference packer
  (`quantize_row_q6_K_ref` layout). It checks the plan offsets, both unpackers, the
  re-packer, the dequant formula, a hand-checked block (all codes 42 -> `ql` = `qh` =
  0xAA) and element order, and that degenerate input is rejected.
- On the real probe (10,000 blocks of `blk.0.attn_output`) the fast unpacker equals the
  literal reference decode, and the re-pack reproduces the source planes.

## What the values look like (probe: first 10,000 blocks of blk.0)

- 64 distinct codes, H0 5.774 bits per code.
- Bell centred on 32 with symmetric pairs: (31, 33) = 71,627 / 71,327;
  (28, 36) = 67,678 / 67,664; (22, 42) = 51,968 / 51,741.
- Code 0 is the mode (102,183 of 2,560,000 = 4.0%). Code 63 has 10,937 and code 62
  has 10,217. The Q6_K grid is the asymmetric -32..+31, and llama.cpp's signed-scale fit
  tends to place each 16-weight sub-block's largest-magnitude weight at -32 (code 0),
  the one level with no mirror. This is a native motif of the format, not an artifact.
- Median |d| is 1.85e-6. There are no zero or non-finite `d` values. The first
  dequantized weights are about 1e-3.
- The card's scout probe (1,000 blocks) gives zlib-9 0.729 and xz 0.738.

Full build (all 32 layers, 536,870,912 codes):

- Aggregate H0 is 5.8009 bits. Per-layer H0 lies in 5.7999..5.8029, and the mode is
  code 0 at 4.02-4.04% in every layer, so the layers form one homogeneous regime.
- Code 0 holds 21,594,050 codes (4.02%). Code 1 is a second, smaller spike with
  13,889,784 (2.59%), against 2,732,039 at code 2. Code 63 rises slightly (2,390,313
  vs 2,276,351 at code 62). The bell peaks at code 32 (13,983,137), and the ±k pairs
  agree within about 0.5%.
- Strict v2 preview (`strict_v2.py gate`, run by the builder) returned verdict OK
  with no redundant series. The nearest family is the OOI vel3d beam correlation u8
  at fdist 0.195. No quantized-weight family appeared among the nearest neighbours.

## Provenance and license

- Repository: <https://huggingface.co/bartowski/Mistral-7B-Instruct-v0.3-GGUF>,
  revision `61fd4167fff3ab01ee1cfe0da183fa27a944db48` (lastModified 2024-05-22),
  pinned in every URL. It is ungated (Hub API `gated: false`).
- License: the model card front matter declares `license: apache-2.0` (Hub
  `cardData.license`). The base model card `mistralai/Mistral-7B-Instruct-v0.3`
  (revision `c170c708...`) also declares `license: apache-2.0`. `download.sh` fetches
  both cards, pinned by size and sha256, and greps the license lines.
- Object: `Mistral-7B-Instruct-v0.3-Q6_K.gguf`, 5,947,248,864 B, LFS sha256
  `757d75df...54c3f5`. It is checked with a HEAD (`x-linked-size`, `x-linked-etag`) before
  any range is fetched. The whole-file hash cannot be recomputed from slices. The header
  range is pinned by sha256, and per-slice sha256 values are recorded in
  `downloaded_tensors.tsv`.

## Access path

1. `download.sh` runs the self-test and fetches and greps both model cards.
2. It HEADs the resolve URL and compares `x-linked-size` and `x-linked-etag` with the
   pinned values.
3. It fetches bytes 0-757,983 (the GGUF header plus the 13 padding bytes up to the
   32-aligned data start) and checks their sha256.
4. `q6k_codes.py plan` parses the header and requires: v3, llama, file_type 18,
   32 blocks, quantization_version 2, and all 32 `attn_output` tensors of type 14 with
   dims [4096,4096]. It also requires every tensor to be aligned and contiguous, with
   the data section ending exactly at the file size. It prints absolute byte ranges.
5. Each 13,762,560-byte tensor is fetched with one range request. The request uses
   the resolve URL with `-L`, requires HTTP 206, resumes by appending further ranges,
   and has no `--max-time`. Each slice is then semantically checked (64 codes, H0,
   mode share, finite `d`).
6. `validate` writes the per-slice sha256 values.

Download total: 440,401,920 tensor bytes, plus 757,984 header bytes and 16 KB of
cards (441.18 MB).

## Novelty and nearest families

- Existing 8-bit quantized-weight families: GGUF Q8_0 int8 (`smollm2_135m_q8_gguf_weights`),
  GPTQ int4 codes (`hf_qwen25_14b_instruct_gptq_int4_o_proj_codes_u8`), MXFP4 E2M1
  codes and E8M0 scales, BitNet ternary (`hf_bitnet_b158_2b4t_ternary_weights_i8`),
  and ONNX uint8 (`hf_redhatai_bge_large_pruned50_quant_onnx_weights_u8`).
- None of them has a 64-symbol alphabet. Q8_0 has 256 levels, GPTQ/E2M1 have 16, and
  ternary has 3. Q6_K adds a format-specific code-0 spike on a wide bell (H0 about
  5.8 bits, between GPTQ's 3.4 and Q8_0's ~7).
- This is new content in a known modality (quantized NN weights), not a new modality.
  The screened-out `hf_unsloth_mistral7b_v03_bnb_nf4_o_proj_codes_u8` card used the
  same base weights in a 16-symbol NF4 format.
- Strict v2 decides at build time. If it returns WEAK against Q8_0, GPTQ or ONNX u8,
  the rejection stands and the data is not re-packaged.
