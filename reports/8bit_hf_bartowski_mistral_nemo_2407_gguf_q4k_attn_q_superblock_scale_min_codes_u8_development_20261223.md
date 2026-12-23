# Mistral-Nemo-Instruct-2407 GGUF Q4_K attn_q sub-block scale and min codes (uint8): development report

## Outcome

Accepted `hf_bartowski_mistral_nemo_2407_gguf_q4k_attn_q_superblock_scale_min_codes_u8`.

The recipe collects the 6-bit quantization metadata of llama.cpp Q4_K super-blocks: the sub-block scale code `sc` and the sub-block min code `m`. They come from the attention query projection of all 40 transformer blocks of bartowski's imatrix Q4_K_M requantization of Mistral-Nemo-Instruct-2407.

This is different material from the accepted GGUF weight-code families:
- `hf_bartowski_mistral7b_v03_gguf_q6k_attn_output_codes_u8` (Q6_K codes);
- `hf_qwen25_7b_instruct_gguf_q3k_attn_q_codes_i8` (Q3_K codes);
- `smollm2_135m_q8_gguf_weights` (Q8_0).

It is also different from the 8-bit float block-scale families (gpt-oss MXFP4 E8M0 exponents, NVFP4 E4M3 block scales). Those collect float-format scales; this family collects integer codes relative to the maximum of each super-block.

Novelty label: `new_content_same_modality`, because the measurement type `nn_quantization_scales` already has 8-bit members. Strict v2 measured it as not a clone (verdict OK).

## Source and rights

- **Repository:** `bartowski/Mistral-Nemo-Instruct-2407-GGUF`, revision `a2dd64a0a76ea1bdb2bb6ab6fa5496b003c7c908`. It was quantized with llama.cpp b4014, imatrix option.
- **File:** `Mistral-Nemo-Instruct-2407-Q4_K_M.gguf`
  - size 7,477,208,192 B;
  - LFS sha256 `7c1a10d202d8788dbe5628dc962254d10654c853cae6aaeca0618f05490d4a46`, checked by HEAD (`x-linked-size` / `x-linked-etag`).
- **Header range:** bytes 0..7,885,951, sha256 `c324172840fb89213d1c5946c79de715ca2c65f343f6007400682a0187b6c693`.
- **License:** Apache-2.0, from three sources:
  - the pinned bartowski card (sha256 `987b6337…`): `license: apache-2.0`;
  - the pinned upstream `mistralai/Mistral-Nemo-Instruct-2407` card at `04d8a905…` (sha256 `44537799…`): `license: apache-2.0` and "Released under the **Apache 2 License**";
  - the GGUF header KV: `general.license = apache-2.0`.
- Both repositories are ungated. No credentials are used.

## Shape and conversion

**Natural record.** One complete Q4_K tensor `blk.N.attn_q.weight`:
- [5120, 4096] = 81,920 super-blocks of 144 B = 11,796,480 B.
- Offsets come from the parsed header: GGUF v3, 363 tensors, 44 KV, data_start = align32(7,885,921) = 7,885,952.
- All tensors must be contiguous and end exactly at the file size.

**Unpacking.** Each block is `[d f16][dmin f16][scales 12 B][qs 128 B]`. The 12-byte `scales` field is unpacked with ggml `get_scale_min_k4`, giving 8 scale codes and 8 min codes per block. Codes are written as uint8 in stored order, one row-major [4096 rows, 160 sub-blocks] matrix per layer and series. `d`, `dmin` and the 4-bit `qs` codes are not emitted.

**Exclusions.** Only `attn_q` is taken:
- `attn_v` and `ffn_down` mix Q4_K and Q6_K, and the output head is Q6_K;
- the other Q4_K roles are excluded to keep one tensor regime.

## Accepted output

| Series | Samples | Values/sample | Bytes | Code-63 share per layer | H0 per layer (bits) | Per-layer minimum | Aggregate mean |
|---|---|---|---|---|---|---|---|
| `mistral_nemo_2407_q4k_attn_q_subblock_scale_codes_u8` | 40 | 655,360 | 26,214,400 | 12.24–12.72% | 4.91–5.31 | 4–10 | 49.229 |
| `mistral_nemo_2407_q4k_attn_q_subblock_min_codes_u8` | 40 | 655,360 | 26,214,400 | 11.74–12.27% | 5.20–5.54 | 0–5 | 45.312 |

- Total primary output: 80 samples, 52,428,800 values, 52,428,800 B.
- Download: 479,775,556 B on disk, of which 471,859,200 B are the 40 tensor extents.
- Maximum is 63 and the mode is 63 in every sample. All 80 sample hashes are distinct.

**Strict v2.**
- Scales: nearest is `tr_ood:vel3d_beam_correlation_u8` (fdist 0.167, d_bf 0.140); best_bf 1.616; gap −0.09%.
- Mins: nearest is local `mistral7b_v03_q6k_attn_output_codes_u8` (fdist 0.104, d_bf / c_top3 0.106, not a clone); best_bf 1.527; gap −0.07%.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **gate.py:** passed with no warnings.
- **verify.sh:** I ran it myself; it passed in about 7 s.
  - It re-packs both stored streams into the 12 packed bytes of every block and compares them byte for byte with the source slices.
  - It runs the literal `get_scale_min_k4` decoder on every 97th block and on the last block.
  - It re-checks the manifest counts and sizes.
- **Independent decode:** I wrote a decoder from the ggml spec in `/tmp/autocollect/…`, without the recipe code. On 3,000 random blocks in each of layers 0, 7, 19, 33 and 39, all 15,000 blocks matched the stored samples.
  - The f16 `d` / `dmin` values were finite and plausible (medians about 5e-5 to 7e-5 and 4e-4 to 6e-4), which confirms the extents are aligned.
- **Component structure:** the means at each of the 8 sub-block positions are flat (for example 49.3–49.5 in layer 7), so each series is one exchangeable component and not an interleave. Scale and min are correlated (r ≈ 0.63, about 8% equal pairs) but are distinct quantities, and Strict v2 did not cluster them.
- **Header:** my own parse confirmed:
  - `general.license = apache-2.0`, `general.file_type = 15`, `llama.block_count = 40`;
  - a single `quantize.imatrix.file`;
  - all 40 `attn_q` tensors are type 12 with dims [5120, 4096];
  - `attn_v` and `ffn_down` are a 20/20 Q4_K/Q6_K mix, which is why they are excluded.
- **Rights:** I read both downloaded cards; their sha256 values match the manifest pins, and the license lines are present. No tokens or credentials appear in any script. build.sh and verify.sh read only local `.data` files.
- **Novelty:**
  - `novelty.py --terms` matches only this candidate.
  - `novelty.py --url` crashes inside the tool on another recipe's malformed URL ("Invalid IPv6 URL"), so I grepped the manifests directly. bartowski appears only in the imatrix f32 recipe, the Mistral-7B Q6_K code recipe and SmolLM2 Q8_0. None uses this file, and none collects K-quant scale or min codes.
  - The registry has no Q4_K or Mistral-Nemo entry; the rejected Granite Q2_K recipe collected weight codes.
- **Volume:** the 9:1 download ratio is acceptable. The kept signal is 52 MB in absolute terms, and the scales are physically interleaved with the weight codes, so no leaner source exists.
