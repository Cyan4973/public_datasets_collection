# SpectraSuite QuantLM 390M 4-bit Unpacked: group-128 4-bit projection weights (float16)

This recipe collects all 168 linear-projection weight matrices of
[SpectraSuite/QuantLM_390M_4bit_Unpacked](https://huggingface.co/SpectraSuite/QuantLM_390M_4bit_Unpacked)
at revision `827419f57e01dd4d567429ca4359bd6035a139a5`. These are the q/k/v/o
attention and gate/up/down MLP projections of each of the 24 decoder layers.
QuantLM is the quantized arm of the Spectra suite (Kaushal et al.,
arXiv:2407.12327): FloatLM checkpoints quantized after training to 3/4/6/8
bits. The publisher releases it as "QuantLM, unpacked to FP16 format -
compatible with FP16 GEMMs".

- One primary series, `quantlm_390m_4bit_g128_proj_weight_f16`: native IEEE
  binary16, little-endian, `float_format = "ieee754"`.
- One sample per tensor (`whole_neural_network_linear_layer_weight_tensor`),
  row-major `[out_features, in_features]`:
  - 96 attention tensors `[1024, 1024]`
  - 48 gate/up tensors `[2560, 1024]`
  - 24 down tensors `[1024, 2560]`
- 168 samples, 289,406,976 values, 578,813,952 bytes.

The series layout (one series, one sample per tensor, same file naming) is the
same as the accepted `hf_spectrasuite_trilm_390m_ternary_proj_f16`. The
safetensors header is byte-identical to TriLM's (same architecture and tensor
order). The weight values follow a different regime, described below.

## What the material looks like

Probe of four 256 KiB tensor slices (4,096 groups, 2026-12-21: layer-0 q,
layer-5 v, layer-12 down, layer-23 up):

- Every run of 128 consecutive words holds at most 16 distinct binary16
  values. Because `in_features` is 1024 or 2560, these runs are exactly the
  quantization groups along the input dimension.
- Every probed group lies on a lattice `k * d_g`, with integer codes `k` in
  `[-8, 7]` (symmetric 4-bit) and one step `d_g` per group.
- Code 0 (exact `+0.0`) occurred in every probed group. No `-0.0` was seen.
- The mean number of levels per group is 13.9–14.0 for the layer-5/12/23
  slices and 10.5 for layer-0 q_proj. Layer-0 q_proj is about 40% zeros; the
  other slices are about 15% zeros.
- Because `d_g` changes from group to group, one tensor slice already holds
  about 5,400–6,100 distinct words.
- zlib -9 compresses the slices by 1.80–1.82x (2.60x for layer-0 q).
- As a misalignment control, 128-word windows shifted by 64 hold up to 24–30
  distinct words, so the group boundaries really sit at multiples of 128.

This differs from the TriLM recipe, where each tensor has exactly four words
`{±s, ±0}` with one scale per tensor. It also differs from the dense
`hf_smolllm2_135m_safetensors_f16` and from 2:4-pruned dense
`hf_redhatai_tinyllama_pruned24_down_proj_f16`. The realized per-tensor
statistics (levels histogram, lattice-conforming groups, groups with a zero,
zero counts, min/max) are written to `samples.jsonl` and
`filtered/<id>/ingest_stats.json`.

Full-build realization (2026-12-21): 168 samples, 578,813,952 bytes,
289,406,976 values. All 2,260,992 groups are on the lattice and all of
them contain an exact `+0.0`. The build found no `-0.0`. The mean number of
levels per group is 13.92 overall; by tensor it ranges from 10.46 (layer-0
k_proj) up to 14.0. Each tensor has 7,890–14,558 distinct words, and the
largest single-word share in any tensor is 0.359. The zero fraction is 0.153.
A local `strict_v2.py gate` preview returned verdict STRONG with no clone.
The nearest family was `juno_mwr_r4_counts_u16` at fdist 0.345, and the
production gap was -38.4%. The TriLM, SmolLM2 and TinyLlama f16 families
were not among the nearest neighbors (all at fdist > 0.51).

### Width honesty

The information content is roughly 4 bits per weight, plus one step per 128
weights, stored in 16-bit words. The FP16 "Unpacked" form is the only form
the publisher releases. The SpectraSuite Hub organisation lists QuantLM_390M
only as `QuantLM_390M_{3,4,6,8}bit_Unpacked`, and there is no packed-code or
scale-plus-code repository (checked through the Hub API on 2026-12-21). So
the binary16 words are the released object, not a widening by this recipe.
The recipe copies the stored words byte for byte, with no decode/re-encode
and no signed-zero canonicalisation. It does not split codes and scales into
derived streams.

### Excluded tensors

These tensors are not fetched:

- `model.embed_tokens.weight`
- `lm_head.weight`
- the 48 per-layer RMSNorm weights
- `model.norm.weight`

They are dense, unquantized FP16. A probe of layer-0 `input_layernorm` showed
about 125 distinct words per 128-value window, a different regime.

The 3/6/8-bit 390M siblings, the larger QuantLM sizes, FloatLM and TriLM are
also left out on purpose. Different bit depths mean different lattices, and so
different families.

## License

The pinned README of this repository (854 bytes, sha256
`3c009d64c1deee8706e3b3fef24d73d6ea4019893be56c61dd65abee8d5d0dba`) has front
matter `license: apache-2.0` and the body line `* License: Apache 2.0`. For
the pinned revision, the Hub API reports:

- `cardData.license = "apache-2.0"`
- `gated = false`
- `private = false`

`download.sh` re-asserts all of these. Attribution: SpectraSuite / Nolano AI,
https://github.com/NolanoOrg/SpectraSuite.

## Pipeline

1. `download.sh`:
   - Checks the Hub API for the pinned revision: sha, license, not gated, and
     the `model.safetensors` LFS sha256 `ff33ae25...eddd` with size
     784,984,216.
   - Fetches the README and `config.json`, both sha256-pinned. It also checks
     that the card's title line is `# QuantLM 390M 4 bit`.
   - Range-GETs the safetensors header: bytes 0-24,727, `N = 24,720`,
     sha256-pinned, 219 tensors, all `F16`.
   - Plans the 168 `*_proj.weight` tensors from the header. Each range length
     must equal `prod(shape) * 2`.
   - Fetches each tensor with resumable curl ranges: `--speed-limit` /
     `--speed-time` stall detection, appends only from 206 answers, and a
     `--max-filesize` guard. It downloads about 579 MB and never fetches the
     full file.
   - Validates every tensor:
     - exact size
     - finite binary16 only
     - at most 16 distinct words per 128-word group
     - at least 99.9% of groups on an integer lattice with `|k| <= 8`
     - more than 16 distinct words per tensor
2. `build.sh` re-runs these checks. It copies each tensor's bytes unchanged
   to `samples/<id>/quantlm_390m_4bit_g128_proj_weight_f16/layerLL_<proj>.f16`,
   ordered by layer and then q, k, v, o, gate, up, down. It writes
   `samples.jsonl` with the standard fields plus:
   - `source_field`, `shape`, `layer`, `projection`, `sha256`
   - `min_value` / `max_value`, computed from the stored binary16 words
   - `distinct_words` and the signed-zero counts
   - `quant_group_size`, `groups`, `groups_lattice_conforming`,
     `groups_with_zero`, `group_levels_mean` / `max`
   - `max_single_word_fraction`
3. `verify.sh` works independently of the builder:
   - It re-parses the header with its own code and requires each sample to be
     byte-identical to its downloaded range and to match the index sha256.
   - It recounts the per-group level limit and the lattice. The lattice uses
     a different step estimator than the builder (`max|v|/c`).
   - It recounts the word histogram, checks the index min/max, zero counts
     and `distinct_words`, and rejects NaN/Inf.
   - It rejects any tensor where one word fills at least 80%, and rejects
     duplicate contents.
   - It checks the manifest `sample_count` / `total_size_bytes`.

### Self-test

The scripts were tested on a synthetic data directory: the real pinned header
plus tensors tiled from the real probe slices. `validate`, `build.sh` and
`verify.sh` all passed. Each pass over 289 M values takes about 33–48 s.

The following negative cases are rejected:

- a flipped byte in a sample
- a group with 128 distinct words in a download
- a NaN word
- a constant tensor

Both lattice predicates were unit-tested on:

- on-lattice groups, including groups without a ±1 code
- random values
- a half-step value
- an out-of-range code
