# SpectraSuite TriLM 390M ternary projection weights float16 development

## Outcome

Accepted `hf_spectrasuite_trilm_390m_ternary_proj_f16` from the pinned
SpectraSuite `TriLM_390M_Unpacked` Hugging Face release.

TriLM is a LLaMA-architecture language model pretrained with ternary
quantization-aware training (Spectra suite, Kaushal et al., arXiv:2407.12327).
The publisher releases it "unpacked to FP16 format - compatible with FP16
GEMMs". Each linear-projection tensor in that file holds only four binary16
words: `+s`, `-s`, `+0.0` and `-0.0`, for one per-tensor scale `s`.

The family is distinct from the accepted
`hf_bitnet_b158_2b4t_ternary_weights_i8`. That recipe holds int8 `{-1,0,+1}`
codes from a different model and publisher (Microsoft BitNet b1.58 2B4T),
unpacked from 2-bit storage, at 8 bits. This recipe keeps the publisher's
native FP16 words unchanged, scale and signed zeros included. It is the first
16-bit family built on a per-tensor few-word lattice. The novelty label is
`new_content_same_modality`.

## Source and rights

- Repository: `SpectraSuite/TriLM_390M_Unpacked`, revision
  `79cd1fe5a9650ea5342baa2034ecb1b2aaf792e9`
- `model.safetensors`: 784,984,216 bytes, LFS SHA-256
  `3b3adfeaab62345705cd62fe88435a3d701a165ad714c1894681db7b7dda6c6d` (asserted
  via the Hub API)
- Safetensors header: N = 24,720, SHA-256
  `e07061a0c674d4e0aefee79c23a1dbfd98c9fbac573f22fcfce554e203d5350f`; 219
  tensors, all F16
- License: Apache-2.0

The repository's own README (864 B, SHA-256 `285a9a42…0b5e`) states it in two
places: front matter `license: apache-2.0` and the body line `* License: Apache
2.0`. The Hub API for the pinned revision reports `cardData.license =
apache-2.0`, `gated = false` and `private = false`. `download.sh` re-asserts
all of these. Attribution: SpectraSuite / Nolano AI.

## Shape and conversion

Each natural record is one complete linear-projection weight tensor, row-major
`[out_features, in_features]`:

- 96 attention tensors `[1024, 1024]`
- 48 gate/up tensors `[2560, 1024]`
- 24 down tensors `[1024, 2560]`

Only these 168 tensor ranges are fetched by HTTP Range, about 579 MB of the
785 MB file. The following tensors are dense non-ternary FP16, a different
regime, and are never downloaded:

- `embed_tokens`
- `lm_head`
- the RMSNorm weights

Each sample is the byte range `[8 + 24720 + begin, 8 + 24720 + end)`, written
unchanged as little-endian IEEE binary16. `-0.0` is preserved bit-exactly.
Every tensor is checked against its pinned scale word in
`scripts/scale_pins.tsv` and must contain only `{s, s|0x8000, 0x0000,
0x8000}`.

## Accepted output

- Primary series: `trilm_390m_ternary_proj_weight_f16` (float16, ieee754,
  little-endian)
- Samples: 168
- Values: 289,406,976
- Bytes: 578,813,952
- Median sample: 1,048,576 values (min 1,048,576, max 2,621,440)
- Distinct words per tensor: exactly 4 in all 168 tensors
- Distinct scales: 117 (0.038788 to 0.344482); q/k/v share one scale in every
  layer
- Word mix:
  - `+s` 85,752,588 (29.63%)
  - `-s` 85,602,155 (29.58%)
  - `+0` 59,040,690 (20.40%)
  - `-0` 59,011,543 (20.39%)
- Zero fraction per tensor: 28.6% (layer-0 up_proj) to 71.5% (layer-0 q_proj),
  median 39.7%
- Most common single word in any tensor: 35.78%
- Aggregate SHA-256 of all samples in index order:
  `f9fa1bdc172bda2d43c7233c3364db385373a431fbc71d9b08807de5dd610b2d`
- Strict v2: STRONG. Nearest family `local:noaa_isd_lite:isd_sky` at fdist
  0.748, best_bf 8.14 (`zl.divide_by_gcd`), gap_pct −1.52. No redundant series,
  sibling, fill or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **Verify.** I ran `verify.sh` myself and it passed (25 s). It checks:
  - byte identity with the downloaded ranges
  - index sha256
  - lattice recount
  - min/max
  - both signed zeros present
  - manifest totals
- **Upstream identity.** A 4 KiB range GET (HTTP 206) of the pinned upstream
  file inside layer-23 down_proj matched the local sample byte-for-byte.
- **Local only.** `build.sh` reads only `.data/downloads/<id>/`. The scripts
  import only stdlib and contain no network code or credentials.
- **Float format.** Read as IEEE half, the scale words are plausible weight
  magnitudes (0x2bea = 0.0618). Read as bfloat16 they would be about 1e-12.
  The header dtype is F16 for all 219 tensors.
- **Content.** I decoded 6 tensors with `array('H')`:
  - per-word entropy is 1.86–1.98 bits
  - layer-0 q/k have 348 all-zero rows and about 270 all-zero columns (dead
    heads and input dimensions), with zero signs split 50/50 inside them
  - the q/k zero-sign agreement is 65%

  This is genuine trained structure, not synthetic.
- **Uniqueness and claims.** All 168 sha256 values are distinct. Every
  statistic claimed in the README reproduces from the index.
- **License.** I read the pinned README and the Hub API JSON myself; the
  Apache-2.0 license applies to this exact repository.
- **Width honesty.** The information is about 2 bits per 16-bit word, but FP16
  is the publisher's documented release format and the recipe copies the
  words unchanged. Nothing is widened.
- **Novelty.** `novelty.py` found no SpectraSuite or TriLM matches anywhere.
  Ternary weights exist only at 8 bits (BitNet), and downstream 16-bit weight
  families are dense smollm tensors.
