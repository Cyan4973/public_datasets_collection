# BitNet b1.58 2B4T native ternary weights int8 development

## Outcome

Accepted `hf_bitnet_b158_2b4t_ternary_weights_i8` from the official Microsoft
BitNet b1.58 2B4T checkpoint.

The model was trained natively with absmean ternary quantization. Every BitLinear
weight is therefore one of {-1, 0, +1}, times one BF16 `weight_scale` per tensor.
This differs from the existing 8-bit `nn_weights` family
`smollm2_135m_q8_gguf_weights`, which holds post-hoc 256-level Q8_0 codes with a
bell-shaped distribution. This recipe holds a trained three-symbol signed
alphabet with about 41% zero mass and row- and head-level sparsity structure. The
modality already exists at 8 bits, so the novelty is labelled new content in the
same modality. The measured zlsim breadth is OK, not STRONG.

## Source and rights

- Source: <https://huggingface.co/microsoft/bitnet-b1.58-2B-4T>, pinned to
  commit `04c3b9ad9361b824064a1f25ea60a8be9599b127`.
- Whole `model.safetensors`: 1,178,623,988 bytes. It is never downloaded whole.
- Safetensors header: bytes 0-61007, SHA-256
  `d1b503b9c09187b74f230df73cb0b18a5567d0732e9bf1e4b65317f4af0d040a`.
- Packed tensors fetched by byte range: 56 tensors, 138,936,320 bytes.
  - Upstream publishes no per-tensor checksum.
  - The SHA-256 of each tensor is pinned in `scripts/packed_sha256.tsv`. These pins come from the first download, not from upstream.
- License: MIT.
  - The pinned `LICENSE` reads "MIT License, Copyright (c) Microsoft Corporation".
  - The model card declares `license: mit` and states "The model weights and code are released under the MIT License".
  - The card's caution against commercial deployment without further testing is advisory, not a license term.

## Shape and conversion

Each natural record is one complete BitLinear weight matrix `W[out, in]`. The scope
is layers 0, 4, 8, 12, 16, 20, 24 and 28 of 30, with all seven projections in each
layer. Taking all 30 layers would unpack to about 2.08 GB, which is over the 1 GB
cap.

The checkpoint stores each matrix as a packed U8 tensor `[R, C]`. Each byte holds
four 2-bit codes, value + 1. The unpack follows `transformers.integrations.bitnet.unpack_weights`:
- The output is int8 `[4R, C]` in C order.
- Row block `i` equals `((packed >> 2i) & 3) - 1`, so the blocks are stacked along dim 0.

This is the rule the transformers offline `AutoBitLinear` load path
(`BitNetDeserialize`) applies to this checkpoint. The packed bytes are a container
encoding: each byte mixes values from rows R apart. They are never emitted.

The values are stored as signed int8 (0xFF, 0x00, 0x01). int8 is the narrowest
standard width. `nasa_pds_voyager1_pws_wideband_waveform_u8` is the precedent for
sub-byte codes stored one per byte. The BF16 `weight_scale` scalars, norms and
embeddings are excluded.

| series | tensors | shapes | samples | bytes |
|---|---|---|---|---|
| `bitnet_attn_proj_ternary_i8` | `self_attn.{q,k,v,o}_proj.weight` | q,o [2560,2560]; k,v [640,2560] | 32 | 131,072,000 |
| `bitnet_mlp_proj_ternary_i8` | `mlp.{gate,up,down}_proj.weight` | gate,up [6912,2560]; down [2560,6912] | 24 | 424,673,280 |

## Accepted output

- Primary samples: 56 (32 attention + 24 MLP)
- Primary values and bytes: 555,745,280
- Minimum sample: 1,638,400 values (k/v)
- Median sample: 6,553,600 values
- Maximum sample: 17,694,720 values (gate/up/down)
- Value counts, all samples, (-1, 0, +1): 162,538,289 / 230,619,032 / 162,587,959. That is 41.5% zeros.
  - Attention: 36,461,224 / 58,166,155 / 36,444,621
  - MLP: 126,077,065 / 172,452,877 / 126,143,338
- Per-sample zero fraction: attention 0.361-0.506, MLP 0.380-0.430
- Aggregate SHA-256 of the sample SHA-256s:
  `4c9277110a937d48b66e7f7b66105752cd8638bb326af94810f381fa0bc5aece`

The build self-test passed, and the independent byte-exact re-pack verification
passed against the pinned checkpoint bytes.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself and got `verify=ok` for 56 samples. It re-packs every sample with the `pack_weights` rule and compares the result byte for byte with the checkpoint tensor.
- **Local-only build:** build.sh, verify.sh and the helpers make no network calls.
- **Script ages:** download.sh and the helpers were last modified before the driver's download run.
- **Pins:** I checked all 56 pinned packed digests with `sha256sum --check` and all match.
- **Conversion against upstream code:** I fetched the current transformers `integrations/bitnet.py`. It confirms block stacking along dim 0 (`start = i * packed_shape[0]`) and the offline `AutoBitLinear` unpack path. I checked the docstring numeric example by hand against the self-test.
- **Bytes:** I inspected them with a stdlib script.
  - Only 0x00, 0x01 and 0xFF occur.
  - ±1 counts are symmetric (ratio 0.989-1.004).
  - All 56 sample and packed hashes are unique.
  - H0 is 1.51-1.57 bits/value. Conditioning on the left or upper neighbour gains a little on attention (1.511 -> 1.473 for layer-0 k_proj).
- **Layout proof from the bytes:** in the layer-0 k/q/v matrices, per-row sparsity steps sharply at the 128-row KV-head boundaries: the window jump is 0.40 at multiples of 128 versus 0.18 at multiples of 160. Within each q/k head, rows 0-31 match rows 64-95, which is the HF rotate-half RoPE pairing. So the unpacked matrices are the true logical layout, not a block permutation.
- **Rights:** I read the downloaded LICENSE and model card license section myself. No credential patterns appear in any script.
- **Novelty:** `novelty.py` with `--url`, the terms bitnet/ternary/1.58/bitlinear, and the breadth keys found no ternary or BitNet material locally, in the registry, or downstream.
- **Breadth:** the measured verdict is OK. The nearest family is CMS `GenJetAK8_hadronFlavour` at feature distance 0.077 (attention) and 0.113 (MLP). Its compressor is within 0.3-0.6% on this material, but the feature distance is outside the 0.05 radius. This is near-memoryless small-alphabet material, so it widens alphabet coverage more than it adds local structure.
