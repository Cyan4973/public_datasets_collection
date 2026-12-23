# 1X World Model Cosmos DV8x8x8 video-token uint16 development

## Outcome

I accepted `hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16` from the Apache-2.0
Hugging Face dataset `1x-technologies/world_model_tokenized_data`, release
train_v2.0, pinned to revision `42e3e12fff6848b511583ba6e8afa7f82ef9014e`.

The family holds the discrete video tokens that NVIDIA Cosmos-Tokenizer
DV8x8x8 produced from the egocentric head-camera video of 1X EVE humanoid
robots (30 Hz, 256x256). The tokenizer uses finite scalar quantization with
levels (8,8,8,5,5,5), which gives a 64,000-code vocabulary. The nearest
accepted family is `commaai_commavq_driving_video_vq_tokens_i16`. That one
has 10-bit VQ-VAE codes, 8x16 tokens per frame, from dashcam video. This
family's codes span the full 16-bit range, sit on a 3x32x32 spatio-temporal
latent grid, and carry mixed-radix FSQ digit structure. This is new content
in the video-VQ-token modality, not a new modality.

## Source and rights

- Source: `train_v2.0/videos/video_{0,33,66,99}.bin`, 4 of 100 evenly spaced shards
- Shard bytes: 81,358,848 for shards 0, 33 and 66; 81,321,984 for shard 99. The total download is 325,405,893 B, including the card, the decoder example and the metadata.
- Pinning: each shard is checked against its size and its LFS SHA-256. The dataset card, `cosmos_video_decoder.py`, `metadata.json` and `metadata_<k>.json` are SHA-256 pinned.
- License: Apache-2.0. The evidence:
  - The card front matter has `license: apache-2.0`, and the card closes with "License: Apache-2.0".
  - The HF API reports `cardData.license = apache-2.0` and `gated = false`.
  - The official `1x-technologies/1xgpt` README has a schema.org Dataset block ("compressed image tokens + raw actions across a fleet of EVE robots") with license "Apache 2.0".
- The linked `./LICENSE` file is absent from the repo. The grant rests on the declarations above.
- Not used: the CC-BY-NC-SA 4.0 raw-video repo, the v1.1 MAGVIT2 tokens, and the `states_*` and `segment_idx_*` files.
- Faces were blurred upstream before tokenization. Only lossy discrete codes are emitted.

## Shape and conversion

Each shard is a headerless little-endian int32 memmap of shape
`(ceil(shard_num_frames/17), 3, 32, 32)`. The official decoder example
documents this layout, and the recipe checks it without executing the
decoder. Each leading-axis slab comes from one independent tokenizer
encode/decode call over a 17-frame window: latent frame 0 covers the first
frame, and latent frames 1 and 2 cover 8 frames each.

That slab is the natural record. Episode ids are per-frame and not aligned
to the 17-frame grid, and a whole shard would concatenate about 6,600
records. Cross-chunk dependence is weak: consecutive chunks match at the
same position in 0.7% of cells at the median.

Each slab is written as 3,072 little-endian uint16 values in C order
(latent frame, row, column). The int32 to uint16 narrowing is exact: every
value is checked to lie in 0..63,999 in download, build and verify, and the
upper 16 bits are zero throughout. The only exclusions are the four partial
final windows (2 real frames in shards 0/33/66, 14 in shard 99), because
upstream padding is undocumented.

## Accepted output

| Measure | Value |
|---|---|
| Primary samples | 26,477 (6,620 + 6,620 + 6,620 + 6,617) |
| Primary values | 81,337,344 |
| Primary bytes | 162,674,688 |
| Sample size | 3,072 values (6,144 B) each |
| Excluded | 4 partial final windows; 0 degenerate, 0 duplicate |
| Global range | 0..63,999; 63,974 of 64,000 codes occur |
| Distinct codes per chunk | 1,574 / 2,550 / 2,668 / 2,747 / 2,920 (min / p25 / median / p75 / max) |
| Lag-1024 repeat rate | mean 0.0751, median 0.0337, p90 0.2158, max 0.6641 |
| Lag-1 repeat rate | mean 0.00077 |
| Strict v2 | OK. Nearest `nasa_pds_msl_sam_tls_laser_scans_i16:tls_h2o_science_harm_highgain_i16`: fdist 0.2801, d_bf 0.171, c_top3 0.206. best_bf 1.032 (`zl.range_pack`), gap -3.53%, mode share 0.0029. |

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself and it printed `verify_ok` with the numbers above. build.sh contains no network calls; it only re-checks local SHA-256 values and runs the stdlib decoder.
- **Bytes:** I decoded 10 random samples across all four shards with `struct '<3072H'`:
  - ranges about 0..63,999 with 2,264 to 2,814 distinct codes per chunk
  - lag-1 repeat rate about 0.001; lag-1024 repeat rate from 0.000 to 0.32
  - xz ratio 1.00 to 1.30
  - all six FSQ mixed-radix digits bell-shaped and non-uniform
- **Width and duplicates:** in shard 0, all upper int32 halves are zero, so the narrowing is lossless. Consecutive chunks match at the same position in at most 0.53 of cells (shard 0) and 0.24 (shard 99), so there are no near-duplicates.
- **Rights:** I read the downloaded card and the live HF API metadata (sha matches the pin, not gated, apache-2.0). I also checked the 1xgpt GitHub schema.org license block. No credentials appear in any script.
- **Novelty:** `novelty.py --url` crashes on an unrelated manifest, so I used `--terms` plus a grep of datasets/, attempts/, the pipeline ledger and the audit. The only hit is this candidate itself.
  - `--type video_vq_tokens` returns only commavq. There are no instrument-line or archive matches.
  - Downstream le-u16 has only text-token families (bert/gpt2/t5).
  - The driver's Strict v2 reports no redundant series, sibling clones, fill warnings or interleave warnings.
