# SpectraSuite QuantLM 390M 4-bit group-128 projection weights float16 development

## Outcome

Accepted `hf_spectrasuite_quantlm_390m_4bit_proj_f16` from the pinned SpectraSuite `QuantLM_390M_4bit_Unpacked` Hugging Face release.

QuantLM is the post-training-quantized arm of the Spectra suite (Kaushal et al., arXiv:2407.12327): FloatLM checkpoints quantized to 3, 4, 6 or 8 bits. The publisher releases QuantLM only "unpacked to FP16 format - compatible with FP16 GEMMs". In every linear-projection tensor of the 4-bit model, each run of 128 consecutive weights along the input dimension takes at most 16 binary16 values. Each value is `k * d_g`, with an integer code `k` in [-8, 7] and one step `d_g` per group.

How it differs from neighbouring families:
- **`hf_spectrasuite_trilm_390m_ternary_proj_f16`:** same architecture and the same safetensors header, but a separately trained ternary model with four words `{±s, ±0}` and one scale per tensor.
- **`hf_qwen25_14b_instruct_gptq_int4_o_proj_codes_u8`:** bare 4-bit codes at 8 bits.
- **`hf_qwen25_7b_instruct_awq_group_scales_f16`:** scales only.
- **SmolLM2 and TinyLlama 2:4-pruned:** dense FP16.

This is the first 16-bit family with per-group multi-level dequantized weight lattices. Novelty label: `new_content_same_modality`.

## Source and rights

- Repository: `SpectraSuite/QuantLM_390M_4bit_Unpacked`, revision `827419f57e01dd4d567429ca4359bd6035a139a5`
- `model.safetensors`: 784,984,216 bytes, LFS SHA-256 `ff33ae258f33b9615883c2b7b4cf3e7d1052f5aebeba1718caf75b0f4b95eddd` (asserted via the Hub API)
- Safetensors header: N = 24,720, SHA-256 `e07061a0c674d4e0aefee79c23a1dbfd98c9fbac573f22fcfce554e203d5350f`, 219 tensors, all F16. It is byte-identical to the TriLM 390M header.
- License: Apache-2.0

The repository's own README (854 B, SHA-256 `3c009d64…0dba`) states the license twice: front matter `license: apache-2.0` and the body line `* License: Apache 2.0`. The Hub API for the pinned revision reports `cardData.license = apache-2.0`, `gated = false` and `private = false`. `download.sh` re-asserts all of these. Attribution: SpectraSuite / Nolano AI.

## Shape and conversion

Each natural record is one complete linear-projection weight tensor, row-major `[out_features, in_features]`:
- 96 attention tensors `[1024, 1024]`
- 48 gate/up tensors `[2560, 1024]`
- 24 down tensors `[1024, 2560]`

Only these 168 tensor ranges are fetched by HTTP Range: 578,813,952 bytes of the 785 MB file. The following tensors are dense, unquantized FP16 (a different regime) and are never downloaded:
- `embed_tokens`
- `lm_head`
- the RMSNorm weights

Each sample is the byte range `[8 + 24720 + begin, 8 + 24720 + end)`, written unchanged as little-endian IEEE binary16. There is no decode/re-encode and no signed-zero canonicalisation.

**Width honesty.** The Hub lists 73 SpectraSuite repositories. Every QuantLM repository is `*_{3,4,6,8}bit_Unpacked`; no packed-code or scale-plus-code release exists. The FP16 words are therefore the publisher's native, GEMM-facing artifact, not a local widening. This is the TriLM precedent, and it differs from the screened-out unsloth DeepSeek-R1 bf16 upcast, whose native FP8 original existed upstream.

## Accepted output

- **Primary series:** `quantlm_390m_4bit_g128_proj_weight_f16` (float16, ieee754, little-endian)
- **Samples:** 168
- **Values:** 289,406,976
- **Bytes:** 578,813,952
- **Median sample:** 1,048,576 values (min 1,048,576, max 2,621,440)
- **Quantization groups:** 2,260,992, all on the integer lattice
  - all contain an exact `+0.0`
  - `-0.0` count: 0
- **Levels per group:** histogram from 4 to 16, mean 13.92. Per-tensor mean runs from 10.46 (layer-0 k_proj) to 14.00.
- **Distinct words per tensor:** 7,890 to 14,558
- **Zero fraction:**
  - overall 0.153
  - per tensor 0.149 to 0.359 (layer-0 k_proj)
- **Largest single-word share in any tensor:** 0.359 (the zero word)
- **Value range:** [-1.1875, 1.2217]
- **Aggregate SHA-256 of all samples in index order:** `a1b48606ab84e1ff1c386f21279aaa467b3655c2b3f255915ef1e61caa221fa1`
- **Strict v2:** STRONG
  - best_bf 2.314 (`zl.sparse_num`)
  - nearest family `local:nasa_pds_juno_mwr_perijove_receiver_counts_u16` at fdist 0.345, d_bf 0.092, c_top3 0.103
  - production gap -38.4%
  - no redundant-series, sibling, fill or interleave warnings

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **Verify.** I ran `verify.sh` myself and it passed in 49 s: 2,260,992 of 2,260,992 groups on the grid. It checks:
  - byte identity with the downloaded ranges
  - index sha256
  - lattice recount with a different step estimator than the builder
  - min/max and zero counts
  - 80% fill guard
  - duplicate check
  - manifest totals
- **Upstream identity.** Independent 4 KiB range GETs (HTTP 206) of the pinned upstream file, inside `layer03_v_proj` and `layer17_gate_proj`, matched the local samples byte for byte.
- **Local only.** `build.sh` reads only `.data/downloads/<id>/`. The scripts import only stdlib and contain no network code or credentials.
- **Float format.** Read as IEEE half, mean |w| is 0.014–0.021. Read as bfloat16, the same bits would be about 1e-11 to 1e-14. The header dtype is F16 for all 219 tensors, and `float_format = ieee754` appears in both the manifest and all 168 index rows.
- **Content.** I decoded 8 tensors with `array('H')`:
  - Codes reconstruct in [-8, 7] with a bell-shaped histogram peaking at 0.
  - Each tensor has 1,261–3,746 distinct per-group steps, and steps vary within a row.
  - Order-0 entropy is 9.3–11.3 bits per word.
  - Group-boundary control: aligned 128-windows have at most 16 levels. Windows offset by 64 reach 30–31 levels and 256-windows reach 31. The quantization groups are therefore exactly 128 along the input dimension.

  This is genuine group-wise quantization structure, not synthetic.
- **Uniqueness and claims.** All 168 sha256 values are distinct. Every statistic in the README and builder summary reproduces from the index and `ingest_stats.json`.
- **License.** I read the pinned README and the Hub API JSON myself. Apache-2.0 applies to this exact repository.
- **Novelty.** `novelty.py --url` crashes on a malformed URL elsewhere in the repo (a tooling bug outside this recipe). `--terms QuantLM SpectraSuite`, `--type nn_weights` and direct greps of `datasets/`, the registry, the ledger and downstream `16bit/datasets` found no QuantLM material. The only same-archive family is TriLM, whose regime differs.
