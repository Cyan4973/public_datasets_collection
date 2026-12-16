# SpectraSuite TriLM 390M Unpacked: ternary-trained projection weights (float16)

All 168 linear-projection weight matrices of
[SpectraSuite/TriLM_390M_Unpacked](https://huggingface.co/SpectraSuite/TriLM_390M_Unpacked)
(revision `79cd1fe5a9650ea5342baa2034ecb1b2aaf792e9`): q/k/v/o attention and
gate/up/down MLP projections of each of the 24 decoder layers. TriLM is a
LLaMA-architecture language model pretrained with ternary quantization-aware
training (Spectra suite, Kaushal et al., arXiv:2407.12327). The publisher
releases it "unpacked to FP16 format - compatible with FP16 GEMMs".

- One primary series, `trilm_390m_ternary_proj_weight_f16`: native IEEE binary16,
  little-endian, `float_format = "ieee754"`.
- One sample per tensor (`whole_neural_network_linear_layer_weight_tensor`),
  row-major `[out_features, in_features]`:
  - 96 attention tensors `[1024, 1024]`
  - 48 gate/up tensors `[2560, 1024]`
  - 24 down tensors `[1024, 2560]`
- 168 samples, 289,406,976 values, 578,813,952 bytes.

## What the material looks like

Each tensor stores only four binary16 words: `+s`, `-s` (`s ^ 0x8000`), `+0.0`
(`0x0000`) and `-0.0` (`0x8000`), where `s` is that tensor's single positive
scale. The scale is the absmean-style ternary scale from training; it
ranges from 0.0388 to 0.3445, with 117 distinct scale words across the 168
tensors. Inside a layer, q, k and v share one scale, which fits a fused-QKV
scale during training. The realized build (2026-12-16, all 168 full
tensors) shows the following word mix:

- All 168 tensors contain exactly 4 distinct words.
- Overall: `+s` 29.63%, `-s` 29.58%, `+0` 20.40%, `-0` 20.39%. The two
  zero signs are balanced (59,040,690 `+0` against 59,011,543 `-0`).
- Per-tensor zero fraction ranges from 28.6% (layer-0 up_proj) to 71.5%
  (layer-0 q_proj), with a median of 39.7%. Layer-0 q/k/v are the most
  sparse (64–72% zero, split about evenly between `+0` and `-0`).
- The most common single word in any tensor reaches 35.8% (layer-0 q_proj,
  `+0`), well under the 80% fill threshold.

(An earlier 64 KiB-prefix probe had suggested layer-0 q/k were about 98%
zero. The full tensors do not bear that out; the prefix was not
representative.)

### Width honesty

The information content is about 1.6 to 2 bits per weight, stored in 16-bit
words. That is the publisher's native, documented release format for this
model, not a widening by this recipe. The recipe writes the stored words
byte-for-byte: no decode/re-encode, and `-0.0` is never canonicalised. The
sign of zero carries information: ternary zeros are split about evenly
between `+0.0` and `-0.0`. Most plausibly that sign is the sign of the latent
weight that rounded to zero; this is inferred, not documented by the
publisher. So the stored alphabet really is 4 symbols per tensor, not 3. A
packed 2-bit ternary representation of a different model (Microsoft BitNet,
`{-1,0,+1}` int8) already exists as `hf_bitnet_b158_2b4t_ternary_weights_i8`.
This recipe is the float16 counterpart: per-tensor scaled values with signed
zeros, from a different publisher and training recipe, at a different width.

### Excluded tensors

These are dense, non-ternary FP16, a different compression regime, and are
not fetched:

- `model.embed_tokens.weight`
- `lm_head.weight`
- the 48 per-layer RMSNorm weights
- `model.norm.weight`

The sibling `TriLM_390M_Unpacked_ckpts` repository is not used, and neither
are the SpectraSuite QuantLM/FloatLM repositories.

## License

The pinned README of this repository (864 bytes, sha256
`285a9a42d2b2f54a2c5738220524fdcc1fbc5d88c0ef29e6a96e6173cca60b5e`) has front
matter `license: apache-2.0` and the body line `* License: Apache 2.0`. The Hub
API for the pinned revision gives `cardData.license = "apache-2.0"`,
`gated = false` and `private = false`. `download.sh` re-asserts all of these.
Attribution: SpectraSuite / Nolano AI, https://github.com/NolanoOrg/SpectraSuite.

## Pipeline

1. `download.sh` does the following:
   - Checks the Hub API for the pinned revision: sha, license, not gated, and
     the `model.safetensors` LFS sha256 `3b3adfea...6c6d` and size 784,984,216.
   - Fetches the README and `config.json` (sha256-pinned).
   - Range-GETs the safetensors header: bytes 0-24,727, `N = 24,720`,
     sha256-pinned, 219 tensors, all `F16`.
   - Plans the 168 `*_proj.weight` tensors from the header (each range length
     must equal `prod(shape) * 2`) and range-fetches each one with resumable
     curl (`--speed-limit/--speed-time` stall detection, 206-only appends,
     `--max-filesize` guard). About 579 MB is downloaded; the full file is
     never fetched.
   - Validates every tensor: exact size, every word in
     `{s, s|0x8000, 0x0000, 0x8000}` with `s` pinned in
     `scripts/scale_pins.tsv`, both `+s` and `-s` present, and at least 3
     distinct words.
2. `build.sh` re-runs the lattice check and copies each tensor's bytes
   unchanged to
   `samples/<id>/trilm_390m_ternary_proj_weight_f16/layerLL_<proj>.f16`, ordered
   by layer and then q, k, v, o, gate, up, down. It writes `samples.jsonl` with
   the standard fields plus:
   - `source_field`, `shape`, `layer`, `projection`
   - `sha256`
   - `min_value`/`max_value`, computed from the stored binary16 words (that
     is, `-s`/`+s`)
   - `scale_word`/`scale_value`
   - per-word counts and `max_single_word_fraction`

   It also writes `filtered/<id>/ingest_stats.json` with the aggregate word-class
   fractions and the scale of every tensor.
3. `verify.sh` independently does the following:
   - Re-parses the header and re-derives the 168 expected tensors.
   - Requires each sample to be byte-identical to its downloaded range and to
     match the index sha256.
   - Recounts the lattice and rejects NaN/Inf.
   - Checks the index fields and min/max.
   - Requires both signed-zero classes in the output (guards against
     canonicalisation) and more than one distinct scale.
   - Checks the manifest `sample_count`/`total_size_bytes`.

The parser and the checks were self-tested on a synthetic data directory made
of the real header plus synthetic lattice tensors. Negative tests (a flipped
signed zero in a sample, an off-lattice word in a download) are rejected.

## Per-tensor scales (pinned in `scripts/scale_pins.tsv`)

| layer | q/k/v (shared) | o_proj | gate_proj | up_proj | down_proj |
|---:|---:|---:|---:|---:|---:|
| 0 | 0.06183 (`0x2bea`) | 0.03879 (`0x28f7`) | 0.12378 (`0x2fec`) | 0.15552 (`0x30fa`) | 0.20264 (`0x327c`) |
| 1 | 0.11279 (`0x2f38`) | 0.14172 (`0x3089`) | 0.13147 (`0x3035`) | 0.12207 (`0x2fd0`) | 0.17578 (`0x31a0`) |
| 2 | 0.15027 (`0x30cf`) | 0.17664 (`0x31a7`) | 0.17041 (`0x3174`) | 0.16516 (`0x3149`) | 0.21240 (`0x32cc`) |
| 3 | 0.15662 (`0x3103`) | 0.17053 (`0x3175`) | 0.19348 (`0x3231`) | 0.17908 (`0x31bb`) | 0.22986 (`0x335b`) |
| 4 | 0.15613 (`0x30ff`) | 0.17529 (`0x319c`) | 0.21045 (`0x32bc`) | 0.19202 (`0x3225`) | 0.22607 (`0x333c`) |
| 5 | 0.16577 (`0x314e`) | 0.19128 (`0x321f`) | 0.20325 (`0x3281`) | 0.18750 (`0x3200`) | 0.22583 (`0x333a`) |
| 6 | 0.17212 (`0x3182`) | 0.20312 (`0x3280`) | 0.21008 (`0x32b9`) | 0.18933 (`0x320f`) | 0.22717 (`0x3345`) |
| 7 | 0.16345 (`0x313b`) | 0.20081 (`0x326d`) | 0.21008 (`0x32b9`) | 0.19092 (`0x321c`) | 0.23486 (`0x3384`) |
| 8 | 0.17615 (`0x31a3`) | 0.21411 (`0x32da`) | 0.21228 (`0x32cb`) | 0.19885 (`0x325d`) | 0.24170 (`0x33bc`) |
| 9 | 0.18359 (`0x31e0`) | 0.23499 (`0x3385`) | 0.22253 (`0x331f`) | 0.20691 (`0x329f`) | 0.24744 (`0x33eb`) |
| 10 | 0.19421 (`0x3237`) | 0.23474 (`0x3383`) | 0.21790 (`0x32f9`) | 0.21106 (`0x32c1`) | 0.24280 (`0x33c5`) |
| 11 | 0.18701 (`0x31fc`) | 0.23889 (`0x33a5`) | 0.23022 (`0x335e`) | 0.21497 (`0x32e1`) | 0.25195 (`0x3408`) |
| 12 | 0.18835 (`0x3207`) | 0.24658 (`0x33e4`) | 0.23621 (`0x338f`) | 0.21594 (`0x32e9`) | 0.25439 (`0x3412`) |
| 13 | 0.19385 (`0x3234`) | 0.23853 (`0x33a2`) | 0.23340 (`0x3378`) | 0.22668 (`0x3341`) | 0.25928 (`0x3426`) |
| 14 | 0.20935 (`0x32b3`) | 0.24768 (`0x33ed`) | 0.23730 (`0x3398`) | 0.23010 (`0x335d`) | 0.26367 (`0x3438`) |
| 15 | 0.20166 (`0x3274`) | 0.27173 (`0x3459`) | 0.24023 (`0x33b0`) | 0.23340 (`0x3378`) | 0.26685 (`0x3445`) |
| 16 | 0.21155 (`0x32c5`) | 0.28296 (`0x3487`) | 0.25488 (`0x3414`) | 0.24353 (`0x33cb`) | 0.27661 (`0x346d`) |
| 17 | 0.22510 (`0x3334`) | 0.30957 (`0x34f4`) | 0.25903 (`0x3425`) | 0.25098 (`0x3404`) | 0.28467 (`0x348e`) |
| 18 | 0.22168 (`0x3318`) | 0.32861 (`0x3542`) | 0.26880 (`0x344d`) | 0.26172 (`0x3430`) | 0.30005 (`0x34cd`) |
| 19 | 0.20276 (`0x327d`) | 0.31006 (`0x34f6`) | 0.27930 (`0x3478`) | 0.26978 (`0x3451`) | 0.31128 (`0x34fb`) |
| 20 | 0.19080 (`0x321b`) | 0.29443 (`0x34b6`) | 0.28613 (`0x3494`) | 0.28125 (`0x3480`) | 0.32544 (`0x3535`) |
| 21 | 0.19214 (`0x3226`) | 0.29810 (`0x34c5`) | 0.29395 (`0x34b4`) | 0.29297 (`0x34b0`) | 0.33374 (`0x3557`) |
| 22 | 0.19312 (`0x322e`) | 0.31812 (`0x3517`) | 0.29883 (`0x34c8`) | 0.30713 (`0x34ea`) | 0.34448 (`0x3583`) |
| 23 | 0.17529 (`0x319c`) | 0.28320 (`0x3488`) | 0.29956 (`0x34cb`) | 0.29712 (`0x34c1`) | 0.29346 (`0x34b2`) |
