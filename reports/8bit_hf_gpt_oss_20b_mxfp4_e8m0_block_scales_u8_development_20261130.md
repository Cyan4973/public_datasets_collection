# gpt-oss-20b MXFP4 E8M0 block-scale exponents uint8 development

## Outcome

`hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8` is accepted from OpenAI's official MXFP4 checkpoint of `openai/gpt-oss-20b`.

**How the checkpoint stores expert weights.** Every MoE expert MLP weight is stored in OCP Microscaling MXFP4:
- FP4 (E2M1) values, in blocks of 32 along the input dimension.
- One shared UE8M0 scale byte per block, with `scale = 2^(code-127)`.
- The scale bytes are their own typed safetensors tensor (`*_scales`, dtype `U8`).

**What this recipe collects.** All 48 scale tensors, verbatim. The FP4 `*_blocks` payload is never downloaded.

**How it differs from existing 8-bit `nn_weights` families:**
- `smollm2_135m_q8_gguf_weights` holds Q8_0 int8 weight values, and its manifest says the per-block fp16 scales are dropped.
- `hf_bitnet_b158_2b4t_ternary_weights_i8` holds ternary weight values.
- This recipe holds the block exponents themselves: a narrow power-of-two lattice with strong row, expert and depth structure.

The modality (NN checkpoint tensors) is known; the quantity is new. The measured zlsim breadth is OK.

## Source and rights

- Source: <https://huggingface.co/openai/gpt-oss-20b>, pinned to revision `6cee5e81ee83917806bbde320786a8fb61efebee`. The pin appears in every URL.
- The repository is ungated: the Hub API reports `gated: false`.
- Shards: `model-0000{0,1,2}-of-00002.safetensors`, sizes 4,792,272,488 / 4,798,702,184 / 4,170,342,232 bytes. They are never downloaded whole.
- Pinned header lengths: 22240 / 22304 / 7568. The JSON header SHA-256 values are pinned in `scripts/gptoss_scales.py`.
- `model.safetensors.index.json`: 36,355 bytes, SHA-256 `0e085b97…`.
- License: Apache-2.0.
  - The pinned `LICENSE` (11,357 bytes, SHA-256 `58d1e17f…`) is the Apache License, Version 2.0, January 2004.
  - The model card front matter declares `license: apache-2.0`.
  - `USAGE_POLICY` only asks users to comply with applicable law.

## Shape and conversion

Each natural record is one complete `model.layers.L.mlp.experts.<proj>_scales` tensor.

**How each tensor is located and fetched:**
1. The shard header is parsed: an 8-byte LE length, then JSON giving dtype, shape and data_offsets.
2. The plan checks that the index and headers agree.
3. It checks that each header's data section is contiguous and ends exactly at the shard size.
4. It requires dtype U8, shape `[32, rows, 90]`, and a companion `*_blocks` tensor of shape `[32, rows, 90, 16]`.
5. The tensor bytes `8+N+off0 .. 8+N+off1-1` are fetched by HTTP range. Every response must be a 206.

The bytes are written unchanged in native C order `(expert, output_row, input_block)`. There is no dequantization, remapping or widening. 90 blocks = 2880 input features / 32.

| series | tensor | shape | samples | bytes |
|---|---|---|---|---|
| `gpt_oss_20b_down_proj_e8m0_scales_u8` | `down_proj_scales` | [32, 2880, 90] | 24 | 199,065,600 |
| `gpt_oss_20b_gate_up_proj_e8m0_scales_u8` | `gate_up_proj_scales` | [32, 5760, 90] | 24 | 398,131,200 |

The 5760 gate_up rows are the SwiGLU gate and up projections, interleaved row by row, as in the native gpt-oss layout. The bytes show it: rows two apart are equal with probability 0.40, adjacent rows only 0.10.

## Accepted output

- Primary samples: 48 (24 + 24)
- Primary values and bytes: 597,196,800
- Sample sizes: 8,294,400 (down_proj) and 16,588,800 (gate_up_proj); median 12,441,600
- down_proj:
  - codes 117..136 (20 distinct)
  - pooled mode 126 at 0.159; pooled H0 3.32 bits
  - per tensor: 12-17 distinct codes, modal share 0.334-0.705 (14 of 24 tensors above 0.5)
  - modal code by layer rises from 120 (layer 0) to 129 (layers 21-23)
- gate_up_proj:
  - codes 115..128 (14 distinct)
  - pooled mode 121 at 0.376; pooled H0 2.17 bits
  - per tensor: 9-14 distinct codes, modal share 0.270-0.611 (5 of 24 tensors above 0.5)
  - modal code 120/121 in every layer
- Constant 90-block rows: 23 of 2,211,840 (down_proj) and 169 of 4,423,680 (gate_up_proj). No code 0 or 255 and no constant expert slice.
- Download: about 597.3 MB, essentially all of it kept.
- SHA-256 of the concatenated per-sample SHA-256 hex digests, in index order: `5a5e06355bdc853002af8db965180cc3ce3230214ffb96e55b0b2c89fb3ea4fa`

**Stale README line.** The recipe README's Status section still says the zlsim result was not recorded. The driver's measurement below is the authoritative breadth result.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I re-ran it myself and got `verify ok: 48 samples, 597196800 bytes`.
- **Self-test:** `gptoss_scales.py selftest` passes on a synthetic safetensors file.
- **Local-only build:** build.sh and verify.sh call only the local helper on `.data/downloads`, with no network.
- **Script ages:** download.sh (01:54) and the helper (00:44) were last modified before the driver's download run (01:58:29-02:00:32).
- **Independent upstream check:** I made two 4 KB HTTP range GETs at the pinned revision, both answered 206:
  - layer 22 gate_up_proj_scales, tensor offset +5,000,000, in shard 1
  - layer 13 down_proj_scales, offset +1,234,567, in shard 0

  Both match the sample bytes exactly.
- **Header:** I read the downloaded shard headers myself. U8 counts are 40 / 40 / 16 tensors per shard, half of them `*_scales` (20 / 20 / 8). The layer-0 tensor list confirms the `*_scales` shapes [32,2880,90] and [32,5760,90], with companion `*_blocks` [.., 90, 16].
- **Bytes:** I inspected them with a stdlib script.
  - Order-1 entropy along the block axis is 1.04-1.33 bits, against H0 1.32-2.30 bits.
  - Rows carry their own magnitude levels.
  - The expert-level modal code varies within layers.
  - The down_proj mode drifts smoothly with depth.
  - The mode is the typical block magnitude, not a fill value. The driver listed no fill warnings.
  - The magnitudes are plausible: code 120 → 2^-7, so the largest weight in a block is about 0.047.
- **Rights:** I fetched the Hub API at the pinned revision (gated false, license apache-2.0) and the USAGE_POLICY. I read the downloaded LICENSE header and checked its SHA-256 against the pin. The card front matter declares apache-2.0. No credential strings appear in any script.
- **Novelty:** `novelty.py` with the URL and the terms gpt-oss/mxfp4/e8m0/microscaling/block_scales matches only this staging recipe and its ledger row. The type/instrument/archive keys have 0 matches. No existing manifest carries quantization block scales; the SmolLM2 GGUF recipe explicitly drops them.
- **Breadth (driver zlsim):** OK.
  - down_proj: nearest is downstream `mitbih_v5_u8` at distance 0.0886, loss 0.2235.
  - gate_up_proj: nearest is `nasa_pds_voyager1_pws_wideband_waveform_u8` 4-bit codes at distance 0.0589, loss 0.1036.

  Neither is compression-equivalent or within 0.05 feature distance.
- **Scope:** one model, but 48 multi-MB natural tensors, so not thin. The 120b sibling would be a separate family.
