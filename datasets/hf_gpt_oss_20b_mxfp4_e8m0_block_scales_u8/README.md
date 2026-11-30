# gpt-oss-20b MXFP4 E8M0 Block-Scale Exponents (uint8)

OpenAI's official `openai/gpt-oss-20b` checkpoint stores the weights of every MoE expert
MLP in OCP Microscaling MXFP4: FP4 (E2M1) values in blocks of 32 along the input dimension,
each block sharing one UE8M0 scale byte (`scale = 2^(code-127)`). The scale bytes are a
separate typed safetensors tensor, `model.layers.L.mlp.experts.<proj>_scales`, dtype `U8`.
This recipe collects all 48 of them (24 layers x {`down_proj`, `gate_up_proj`}) verbatim,
one sample per tensor, and never downloads the FP4 `*_blocks` payload.

## Material

| series | tensor | shape `[expert, out_row, block]` | samples | bytes |
|---|---|---|---|---|
| `gpt_oss_20b_down_proj_e8m0_scales_u8` | `model.layers.L.mlp.experts.down_proj_scales` | `[32, 2880, 90]` | 24 | 199,065,600 |
| `gpt_oss_20b_gate_up_proj_e8m0_scales_u8` | `model.layers.L.mlp.experts.gate_up_proj_scales` | `[32, 5760, 90]` | 24 | 398,131,200 |

Total 48 samples, 597,196,800 uint8 values. 90 blocks = 2880 input features / 32.
`gate_up_proj` has 5760 output rows: the SwiGLU gate and up projections fused (2 x 2880).

The two projections stay separate series: they are different matrices with different
exponent populations (down_proj codes drift upward with depth, gate_up_proj stays put).

## What the values look like (realized, full tensors)

Statistics over all 597,196,800 bytes, from `filtered/<id>/ingest_stats.json` (build) and
recomputed independently by `verify.sh`:

| | down_proj (24 tensors) | gate_up_proj (24 tensors) |
|---|---|---|
| code range, pooled | 117..136 (20 codes) | 115..128 (14 codes) |
| pooled mode, share | 126, 0.159 | 121, 0.376 |
| pooled H0 | 3.32 bits | 2.17 bits |
| distinct codes per tensor | 12..17 | 9..14 |
| H0 per tensor | 1.32..2.28 bits | 1.35..2.35 bits |
| modal share per tensor | 0.334..0.705 (14 of 24 above 0.5) | 0.270..0.611 (5 of 24 above 0.5) |
| constant 90-block rows | 23 of 2,211,840 | 169 of 4,423,680 |
| min distinct codes in one expert slice | 7 | 5 |

- No code 0 or 255 anywhere, and no constant expert slice.
- down_proj modal code rises steadily with depth: 120 at layer 0, 125 at layers 8-11,
  126-127 at layers 12-18, 129 at layers 21-23. gate_up_proj stays at mode 120/121 in every
  layer, and its modal share falls from 0.55-0.61 (layers 0-3) to 0.27-0.38 (layers 9-23).

The scales are low-entropy (a narrow power-of-two lattice) but not fill-dominated. The
pooled modal share is 16% for down_proj and 38% for gate_up_proj. The most dominant single
tensor (down_proj layer 22) is 70.5% mode. The mode is the most common block magnitude, not
a no-data value. The screener expected about 41-48%. Per tensor, the realized values span
27-71%, so 19 of the 48 tensors have a mode above one half. The structure along rows,
experts and depth is real: these are the per-block magnitudes of the trained weights. The
index carries `modal_share` per sample.

## Provenance and license

- Repository: <https://huggingface.co/openai/gpt-oss-20b>, revision
  `6cee5e81ee83917806bbde320786a8fb61efebee`, pinned in every URL. Ungated (Hub API
  `gated: false`).
- `LICENSE`: Apache License, Version 2.0, January 2004 (11,357 bytes, sha256 `58d1e17f...`).
  The model card front matter declares `license: apache-2.0`. `download.sh` fetches both
  files and greps them.
- `USAGE_POLICY` (200 bytes): "By using OpenAI gpt-oss-20b, you agree to comply with all
  applicable law." It adds no further restriction.
- Citation: OpenAI, *gpt-oss-120b & gpt-oss-20b Model Card*, arXiv:2508.10925.

## Access path

Each safetensors shard starts with an 8-byte little-endian header length `N` and then `N`
bytes of JSON listing `dtype`, `shape` and `data_offsets` for every tensor. `download.sh`:

1. Fetches `model.safetensors.index.json`, `LICENSE`, `README.md` and `config.json`, each
   pinned by size and sha256.
2. Range-GETs the 8-byte prefix and the JSON header of all three shards. The header
   lengths (22240 / 22304 / 7568) and the header sha256 values are pinned.
3. Runs `gptoss_scales.py plan`. It checks that the index and headers agree. It checks that
   each header's data section is contiguous and ends exactly at the shard's LFS size
   (4,792,272,488 / 4,798,702,184 / 4,170,342,232). It requires exactly 48 `*_scales`
   tensors covering every layer and projection, with dtype `U8`, the shapes above, and
   companion `*_blocks` of shape `[32, rows, 90, 16]`. The scales sit in all three shards
   (20 / 20 / 8), not only the first.
4. For each tensor, range-GETs bytes `8+N+off0 .. 8+N+off1-1` from its shard. The
   `resolve/` URL answers 302 to the HF Xet CAS bridge, which `curl -L` follows, and the
   range is honoured there. Each response must be HTTP 206. A 200, meaning the full shard,
   is refused by `--max-filesize` before any body is written. Interrupted ranges resume by
   appending to the `.part` file.
5. Checks each tensor semantically: exact length, codes inside 64..191 (so no 0 or 255
   runs), at least 4 distinct codes, modal share at most 0.90, no constant expert slice.
   Then it writes `downloaded_tensors.tsv` with per-tensor sha256 values.

Expected download: 597,196,800 tensor bytes plus about 108 kB of metadata.

## Build and verify

- `build.sh` re-runs the plan checks and compares each tensor with the sha256 recorded at
  download. It writes the bytes unchanged to
  `samples/<id>/<series>/layer_LL.bin`, which keeps the native C order
  `(expert, output_row, block)`. It also writes `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-derives the expected tensor set from the index and the headers. It
  compares every sample byte for byte with its downloaded range and recomputes
  min/max/distinct/modal share with a separate code path (`bytes.count`). It re-checks
  degeneracy, rejects duplicates, and checks the manifest `sample_count` and
  `total_size_bytes`.
- `scripts/gptoss_scales.py selftest` checks header parsing, the contiguity check,
  byte-range slicing and the degeneracy checks on a synthetic safetensors file.

## Novelty and caveats

- `novelty.py` (terms gpt-oss, mxfp4, e8m0) finds no recipe, registry, ledger or
  downstream match. The existing 8-bit neural-network material is quantized weight
  values: SmolLM2 Q8_0 GGUF int8, and the rejected Whisper QUInt8 weights, which are
  bell-shaped near-noise bytes. These samples are block exponents instead: a narrow
  power-of-two lattice with a handful of codes and strong row, expert and layer
  structure. The quantity is new; the modality (NN checkpoint tensors) is not.
- Low entropy is the main risk. Small-alphabet categorical uint8 families might sit
  close on entropy features; see Status for the zlsim result.
- One model: the 120b sibling uses the same format, but adding it would mix two
  checkpoints. It is a candidate for a separate family, not part of this one.

## Status

Authored 2026-11-30. Downloaded (597,348,881 bytes, 135 s), built, verified and gate.py PASS
on 2026-11-30: 48 samples, 597,196,800 bytes. The zlsim breadth gate was started but had not
finished when the builder handed off (it was queued behind other candidates' training
jobs), so its result is not recorded here.
