# 1X World Model v2.0: Cosmos DV8x8x8 video tokens (uint16)

The 1X World Model Challenge tokenized dataset
(`1x-technologies/world_model_tokenized_data`, Apache-2.0) contains about 100
hours of egocentric head-camera video from 1X EVE humanoid robots at 30 Hz.
The video was tokenized with NVIDIA Cosmos-Tokenizer **DV8x8x8**, a causal
video tokenizer with finite scalar quantization (FSQ, levels
`(8,8,8,5,5,5)`, 64,000 codes). The tokenizer encodes each 17-frame window of
256x256 frames independently into a `(3, 32, 32)` code tensor. Latent frame 0
covers the window's first frame; latent frames 1 and 2 each cover 8 frames.
`train_v2.0/videos/video_<k>.bin` stores these tensors back to back as a
headerless little-endian int32 memmap of shape `(ceil(frames/17), 3, 32, 32)`
(see the official `cosmos_video_decoder.py`).

This recipe collects four evenly spaced shards (0, 33, 66, 99 of 100). Each
full 17-frame chunk becomes one sample:

- values: FSQ code indices `0..63,999`, little-endian **uint16**
- layout: C order of `(latent_frame, row, col)`, 3,072 values = 6,144 bytes
- realized (build 2026-12-23): 26,477 samples (6,620 + 6,620 + 6,620 + 6,617),
  162,674,688 bytes; the only exclusions are the 4 partial final windows
  (0 degenerate, 0 duplicate chunks)

## Why a chunk is the sample

Each 17-frame window is a separate tokenizer call, and the decoder also
decodes each `(3,32,32)` slab on its own. This makes the chunk the smallest
independently encoded record. The per-frame episode ids (`segment_idx_<k>.bin`,
median segment about 174 frames) are not aligned to the 17-frame grid, so
episodes are not token-level records. Some chunks therefore straddle an
episode boundary, which is how upstream encoded them. Whole shards would be an
arbitrary concatenation of about 6,600 chunks. At 3,072 values, a chunk is
above the 1,000-value median floor.

## Width honesty

Upstream stores the codes as int32. The vocabulary is 64,000 < 65,536, so the
codes are 16-bit by construction. The int32 -> uint16 narrowing is exact and
involves no remapping. `download.sh`, `build.sh` and `verify.sh` each reject
any value `< 0` or `>= 64000`.

## Structure (probe of 11 chunks of shard 0, 2026-12-23)

- 1,781-2,770 distinct codes per 3,072-value chunk; xz gets about 1.33x and
  zlib about 1.15x on 66 KB of uint16.
- **Lag-1024 repeat rate** (same cell, next latent frame within a chunk)
  ranged from 0.003 to 0.553 across the probed chunks (static scenes repeat;
  walking or manipulation does not). The lag-1 repeat rate is about 0.001-0.003.
- Each of the six mixed-radix FSQ digits (`v % 8`, `v//8 % 8`, `v//64 % 8`,
  `v//512 % 5`, `v//2560 % 5`, `v//12800 % 5`) has a bell-shaped, non-uniform
  distribution.
- Realized over all 26,477 samples (`ingest_stats.json`, re-derived by
  `verify.sh`): lag-1024 repeat rate mean 0.075, quantiles
  min 0.000 / p10 0.001 / p25 0.006 / median 0.034 / p75 0.109 / p90 0.216 /
  max 0.664; lag-1 repeat rate mean 0.0008. Distinct codes per chunk range
  1,574-2,920 (median 2,668); 63,974 of the 64,000 codes occur, global range
  0..63,999.

## Run

```bash
bash staging/hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16/download.sh
bash staging/hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16/build.sh
bash staging/hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16/verify.sh
```

`download.sh` fetches, at revision `42e3e12fff6848b511583ba6e8afa7f82ef9014e`,
the dataset card, `cosmos_video_decoder.py`, `train_v2.0/metadata.json` and
`metadata_{0,33,66,99}.json`. All of these are SHA-256 pinned. It checks the
`license: apache-2.0` line, the documented int32 `(ceil(frames/17),3,32,32)`
layout, and `size == ceil(shard_num_frames/17) * 12288` for each shard. It
then downloads the four `video_<k>.bin` shards resumably (`curl -C -`, stall
detection, no `--max-time`). Each shard is pinned by size and LFS SHA-256, and
every int32 in it is range-checked. Total download: 325,405,583 bytes.

`build.sh` re-checks the shard hashes and decodes 12,288-byte slabs with
`array('i')`. It drops the final partial chunk of each shard: frames are not a
multiple of 17, so that chunk holds 2 real frames for shards 0/33/66 and 14
for shard 99. Upstream padding of that window is undocumented. Build also
excludes, and records, any chunk with fewer than 16 distinct codes or an exact
duplicate of an earlier chunk. It writes
`.data/samples/<id>/cosmos_dv8x8x8_video_tokens_u16/shard_<kkk>/chunk_<iiiiii>.bin`,
`.data/index/<id>/samples.jsonl` and `.data/filtered/<id>/ingest_stats.json`.

`verify.sh` re-derives the selection with an independent `struct '<3072i'`
decoder and compares every byte and index field. It rejects stray files,
constant samples, duplicates, and stored values >= 64,000. It checks that
exactly one partial window was dropped per shard, that the series holds at
least 30,000 distinct codes, and that the counts match the manifest.

Logs go to `.data/logs/hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16/`.

## Licence and safety

- The card front matter says `license: apache-2.0`, and the card ends with
  "**License**: [Apache-2.0](./LICENSE)". The linked `LICENSE` file is not
  present in the repository at the pinned revision. The grant rests on the
  card's front matter and that closing line.
- The raw-video sibling `world_model_raw_data` is CC-BY-NC-SA 4.0 and is not
  touched. Neither are the v1.1 MAGVIT2 tokens (2^18 vocabulary, a different
  tokenizer) or the float32 `states_*.bin`.
- The card says faces were blurred for privacy. Only discrete codes of a
  heavily compressed 256x256 video are emitted.

## Risks

- Strict v2: FSQ codes are high-entropy and close to uniform. They may sit
  near other near-uniform 16-bit code streams. The distinguishing structure
  is temporal repetition at lag 1,024 and the 64,000-code mixed-radix range.
  The tokens are not to be reordered or re-encoded to rescue the family.
- The values are categorical code words. The precedent is the accepted
  `commaai_commavq_driving_video_vq_tokens_i16`, which uses a different
  tokenizer (10-bit VQ-VAE, 8x16 per frame, dashcam video).
- Scope: 4 of 100 shards (about 4% of train_v2.0), sized to roughly 160 MB of
  primary output.
