# Microsoft BitNet b1.58 2B4T native ternary weights (int8)

This recipe collects the trained weight matrices of the BitLinear projections
from Microsoft's official BitNet b1.58 2B4T checkpoint. The model was trained
natively with absmean ternary quantization, so every BitLinear weight is one
of {-1, 0, +1}, scaled by a single BF16 `weight_scale` per tensor. Each
sample is one complete weight matrix, unpacked to its logical shape and
stored as signed int8 in row-major (C) order.

- Source: <https://huggingface.co/microsoft/bitnet-b1.58-2B-4T>, pinned to
  commit `04c3b9ad9361b824064a1f25ea60a8be9599b127`
- License: MIT. The repository `LICENSE` is the MIT License, Copyright (c)
  Microsoft Corporation. The model card declares `license: mit` and states
  "The model weights and code are released under the MIT License." The
  download pins and checks both files.
- Scope: layers 0, 4, 8, 12, 16, 20, 24 and 28 of 30 (every fourth layer,
  covering the full depth), with all 7 BitLinear projections per layer. That
  gives 56 matrices, 555,745,280 int8 values and 555,745,280 bytes. Taking
  every layer would unpack to about 2.08 GB, above the 1 GB cap.

## Series

| series | tensors | shapes | samples | bytes |
|---|---|---|---|---|
| `bitnet_attn_proj_ternary_i8` | `self_attn.{q,k,v,o}_proj.weight` | q,o [2560,2560]; k,v [640,2560] | 32 | 131,072,000 |
| `bitnet_mlp_proj_ternary_i8` | `mlp.{gate,up,down}_proj.weight` | gate,up [6912,2560]; down [2560,6912] | 24 | 424,673,280 |

Attention and MLP are kept as separate series. They have different shapes
and different sparsity: a probe of layer 0 found about 47% zeros in `k_proj`
and about 39% in `down_proj`. Each index row records the source tensor name,
layer, module, projection, logical and packed shapes, counts of -1/0/+1, and
both the packed and unpacked SHA-256.

Excluded material: the BF16 `weight_scale` scalars, norms, the embedding
matrix (tied to the LM head) and the separate `-bf16` master-weight
repository.

## Decode

`model.safetensors` (1,178,623,988 bytes) is never downloaded whole.
`download.sh` takes these steps:

1. Fetch the pinned LICENSE, config.json and model card, and check their
   SHA-256.
2. Range-GET the safetensors header, bytes 0-61007, and check its SHA-256.
   This is a u64 length of 61000 followed by the JSON tensor table.
3. Derive the 56 tensor byte ranges from the header. Each absolute offset is
   61008 plus the tensor's `data_offsets`. Fetch each range with curl through
   the Hugging Face 302 redirect to its CDN. Interrupted ranges resume from
   their partial file, and a server that ignores `Range` is rejected with
   `--max-filesize`. The total is 138,936,320 packed bytes.
4. Check every packed tensor: its exact size, that no byte contains the
   unused 2-bit code 3, that all three ternary codes are present, and that
   the zero fraction lies in [0.15, 0.75]. Per-tensor SHA-256 values are
   written to `download_inventory.json` and checked against
   `scripts/packed_sha256.tsv`. Upstream publishes no per-tensor checksum,
   so those 56 digests were pinned from the first successful download on
   2026-11-30.

The unpack follows the code of `transformers.integrations.bitnet.unpack_weights`
([source](https://github.com/huggingface/transformers/blob/main/src/transformers/integrations/bitnet.py)).
A packed uint8 tensor of shape [R, C] becomes an int8 tensor of shape
[4R, C]. Row block i (rows i·R … (i+1)·R−1) equals `((packed >> 2i) & 3) - 1`.
Four values per byte are stacked along dim 0, not interleaved. The
docstring's numeric example agrees with this code, although its prose
explanation does not. `build.sh` first runs a self-test against the docstring
example, and against random ternary matrices packed with a literal port of
`pack_weights` in several shapes. It then maps each packed tensor through
four 256-entry tables.

`verify.sh` does not import the build helper. It re-parses the header, then
re-packs every int8 sample with the `pack_weights` rule (big-integer
arithmetic: sum of (block_i + 1) << 2i), and requires an exact byte match
with the checkpoint tensor. It also checks the value set, per-sample counts
and hashes, the zero-fraction bounds, the sample set, and the manifest
totals. A test that swaps two row blocks in one sample is rejected.

## Run

```bash
bash staging/hf_bitnet_b158_2b4t_ternary_weights_i8/download.sh   # ~139 MB of range requests
bash staging/hf_bitnet_b158_2b4t_ternary_weights_i8/build.sh
bash staging/hf_bitnet_b158_2b4t_ternary_weights_i8/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`). Logs are written to
`$DATA_DIR/logs/hf_bitnet_b158_2b4t_ternary_weights_i8/`.

## Notes and caveats

- The values have about 1.58 bits of information each, and int8 is the
  narrowest standard width that holds them. The packed uint8 bytes are not
  numeric quantities and are never emitted.
- Novelty: the existing 8-bit `nn_weights` material is bell-shaped 256-level
  quantized weights (for example `smollm2_135m_q8_gguf_weights`, Q8_0). This
  recipe contains a trained three-symbol signed alphabet with a large zero
  mass, which is a different statistical regime. `novelty.py` found no
  recipe, registry, ledger or downstream match for "bitnet" or "ternary".
