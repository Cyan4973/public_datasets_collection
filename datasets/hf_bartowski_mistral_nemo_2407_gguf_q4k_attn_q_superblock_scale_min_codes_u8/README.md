# Mistral-Nemo-Instruct-2407 GGUF Q4_K_M: Q4_K attn_q sub-block scale and min codes (uint8)

bartowski's imatrix requantization `Mistral-Nemo-Instruct-2407-Q4_K_M.gguf` (llama.cpp
b4014, `general.file_type` 15 = MOSTLY_Q4_K_M, arch `llama`, 40 blocks,
`quantize.imatrix.*` keys in the header) stores the attention query projection of every
transformer block as Q4_K "k-quant" super-blocks. Each 144-byte block covers 256
consecutive weights of one row:

| bytes   | field        | meaning                                                   |
|---------|--------------|-----------------------------------------------------------|
| 0-1     | `d` f16      | super-block scale of the scale codes                      |
| 2-3     | `dmin` f16   | super-block scale of the min codes                        |
| 4-15    | `scales[12]` | eight 6-bit scale codes + eight 6-bit min codes, packed   |
| 16-143  | `qs[128]`    | 256 4-bit weight codes                                    |

Dequantization is `w = d * sc[j] * q4 - dmin * m[j]` for sub-block `j` (32 weights).
This recipe collects the **6-bit sub-block metadata** `sc` and `m`, not the 4-bit
weight codes and not `d`/`dmin`.

## Material

Two series, 40 samples each (blocks 0..39), 655,360 uint8 values per sample:

| series | value | bytes |
|---|---|---|
| `mistral_nemo_2407_q4k_attn_q_subblock_scale_codes_u8` | scale code `sc` (0..63) | 26,214,400 |
| `mistral_nemo_2407_q4k_attn_q_subblock_min_codes_u8`   | min code `m` (0..63)    | 26,214,400 |

- **Layout:** stored order, super-block-major then sub-block: a row-major
  `[ne1 = 4096 output rows, 160]` matrix (each row is 20 super-blocks x 8 sub-blocks
  along the 5120 inputs).
- **Files:** `samples/<id>/<series>/blk_NN_attn_q_q4k_{scale,min}_codes.bin`.
  `samples.jsonl` also records `shape`, `axes`, `layer`, the absolute source byte range,
  the sha256 of the source slice and of the sample, min/max, mode, mode share, the share
  of code 63 and H0.
- **Statistics (calibration probes, 2,000 aligned blocks each of blk.0/20/39):**
  - scale codes: mode 63 at 12.3-12.8%, 93-95% of super-blocks contain a 63
    (the quantizer maps each super-block's largest sub-block scale to 63), broad
    bell below, mean 45-50, H0 4.9-5.2 bits, minimum 8-18.
  - min codes: mode 63 at 11.6-12.2%, 90-93% of super-blocks contain a 63,
    mean 40-46, H0 5.2-5.5 bits, minimum 1-11.
- **Realized statistics (full build, 40 tensors per series):**
  - scale codes: mode 63 in every layer at 12.2-12.7%, H0 4.91-5.31 bits, per-layer
    minimum 4-10, maximum 63; aggregate H0 4.97 bits, mean 49.2.
  - min codes: mode 63 in every layer at 11.7-12.3%, H0 5.20-5.54 bits, per-layer
    minimum 0-5, maximum 63; aggregate H0 5.25 bits, mean 45.3.
  - Strict v2 (`tools/autocollect/strict_v2.py gate`): verdict OK, no sibling clones.
    Nearest neighbour of the scales is `vel3d_beam_correlation_u8` (fdist 0.167,
    d_bf 0.140). Nearest of the mins is the local Mistral-7B Q6_K attn_output weight
    codes (fdist 0.104, d_bf 0.106, c_top3 0.106).

### Why only attn_q

- The type is asserted per tensor from the parsed header. In this file
  `attn_q`, `attn_k`, `attn_output`, `ffn_gate` and `ffn_up` are Q4_K in all 40
  layers. `attn_v` and `ffn_down` are a 20 x Q4_K / 20 x Q6_K mix, and the output
  head is Q6_K.
- One tensor role keeps each series to one regime: one shape, one quantizer run
  with one imatrix, and one weight statistic. Other roles are not bundled in to pad
  the sample count.
- All 40 layers are taken: the whole natural population of this role.

### Two series, not interleaved

`sc` and `m` are packed together in the same 12 bytes. They are emitted as two
homogeneous series because they are different quantities: `sc` is the step size and
`m` the negated sub-block minimum (positive minima are clamped to 0). They also have
different distributions. If a sibling-clone check judges `m` redundant with `sc`, drop
the min series.

## Decode

Unpacking follows ggml `get_scale_min_k4(j, q)` with `q = scales[12]`:

```
j < 4:  sc = q[j] & 63;                          m = q[j+4] & 63
j >= 4: sc = (q[j+4] & 0xF) | ((q[j-4] >> 6) << 4)
        m  = (q[j+4] >>  4) | ((q[j]   >> 6) << 4)
```

- `build.sh` takes the 12 packed byte columns of all blocks with strided slices and
  combines them with translate tables and big-integer ORs. The OR-ed bit fields are
  disjoint, so the operation is per byte. A tensor takes about 0.2 s.
- `verify.sh` works in the inverse direction. It re-packs both stored streams into
  the 12 packed bytes of every block, compares them byte for byte with the source slice,
  and runs the literal `get_scale_min_k4` port on every 97th block and on the last block.
- The self-test packs synthetic blocks with a transcription of llama.cpp
  `quantize_row_q4_K_ref`'s scale packing. It checks the literal and fast decoders, the
  re-packer, a literal `dequantize_row_q4_K`, hand-checked bit placements (all-63 gives
  `0xFF` x 12, and sub-block 5 high bits land in `q[1]` bits 6-7), and that degenerate or
  out-of-range input is rejected.

## Download

`download.sh` fetches about 480 MB:

- **Model cards:** the two cards used as license evidence, pinned by size and sha256.
- **HEAD check:** the resolve URL must still report `x-linked-size` 7,477,208,192 and
  `x-linked-etag` equal to the LFS sha256.
- **Header:** the 7,885,952-byte header range, pinned by sha256.
- **Plan:** derived from the header. Tensor offsets are never hardcoded: data starts
  at `align32(end of tensor infos)`, and all 363 tensors must be contiguous and end at
  the file size.
- **Tensors:** the 40 `attn_q` extents of 11,796,480 B each. Each is one
  `curl -fL -r start-end` request that must return 206 with the exact length;
  otherwise the whole extent is fetched again. Each slice is then checked semantically.
  A misaligned slice fails the finite-`d` and "super-blocks reach 63" checks.

The resolve URL is always requested with `-L`, because it 302s to a signed xet CDN URL
that is never cached. The kept-to-downloaded ratio is about 1:9 (12 of 144 bytes per
block). No leaner source exists, because the scales are interleaved with the weight
codes inside every block.

## License

Apache-2.0, from three sources:

- The pinned bartowski card front matter: `license: apache-2.0`,
  `base_model: mistralai/Mistral-Nemo-Instruct-2407`.
- The GGUF header: `general.license = apache-2.0`, asserted by the plan step.
- The pinned upstream `mistralai/Mistral-Nemo-Instruct-2407` card: `license: apache-2.0`
  and "Released under the **Apache 2 License**".

Neither repository is gated.

## Novelty

Existing GGUF recipes collect weight codes:

- `hf_bartowski_mistral7b_v03_gguf_q6k_attn_output_codes_u8` (Q6_K codes)
- `hf_qwen25_7b_instruct_gguf_q3k_attn_q_codes_i8` (Q3_K codes)
- `smollm2_135m_q8_gguf_weights` (Q8_0)

`hf_bartowski_llamacpp_imatrix_activation_sumsq_f32` collects bartowski `.imatrix`
files, not GGUF tensors. The existing quantization-scale recipes are gpt-oss MXFP4 E8M0
exponents, NVFP4 E4M3 block scales and AWQ f16 group scales. None of them is a 6-bit
integer code that is relative to its super-block maximum.
