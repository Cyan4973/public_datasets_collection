# JAT BabyAI BossLevel MiniGrid object-grid uint8 development

## Outcome

Accepted `hf_jat_babyai_bosslevel_symbolic_object_grid_u8`, the first symbolic game-state observation family in the corpus. Each sample is one BabyAI BossLevel episode solved by the scripted BabyAI bot. For every step it holds the native MiniGrid `OBJECT_TO_IDX` code of each of the 49 cells of the agent's partially observable 7x7 egocentric view.

The material differs from the accepted categorical rasters (land cover, panoptic and segmentation masks) and from rendered game frames (`hf_pdoom_coinrun_procgen_episode_frames_u8`). It is a short, fixed 49-cell symbolic frame repeated at step period, driven by agent motion, rotation and occlusion. Strict v2 rates it STRONG: the nearest family is at fdist 0.273, and the production model trails the oracle by 26.3% on it.

## Source and rights

- Source: Hugging Face `jat-project/jat-dataset`, config `babyai-boss-level`, pinned commit `921defdd6f8ae5271f2d4925150c48dba0cb3199`.
- Files: train shards `00000`–`00005` of 21, taken whole, 46,606,131 bytes. Each shard's size, SHA-256 (the LFS oid), row count (4,524) and leaf value count are pinned in `resources.tsv`.
- License: Apache-2.0. The card's front matter says `license: apache-2.0`, and its "Licensing Information" section says "This dataset is release under the Apache 2.0 license." `download.sh` re-checks both statements.
- Provenance: the rollouts come from BabyAI as implemented in Farama Minigrid (Apache-2.0), with the mila-iqia BabyAI bot (BSD-3-Clause), adapted by JAT. The third-party text licenses in the card (OSCAR, conceptual-captions) apply to other configs only.
- Safety: procedurally generated gridworlds, with no personal or sensitive data.

## Shape and conversion

One parquet row is one episode. The column `discrete_observations` is an `optional list<optional list<optional int64>>` with max definition level 5 and max repetition level 2. It is decoded by a pure-stdlib parquet reader (`scripts/minipq.py`) covering snappy, the PLAIN INT64 dictionary and RLE/bit-packed levels and indices.

- Repetition level 0 starts an episode, 1 starts a step and 2 continues a step.
- Every step holds exactly 148 values: `[direction, image.flatten()]`, with the image indexed `[x][y][channel]`.
- The data contradict the card's "147 values, direction last" description. The recipe enforces the observed layout and the README documents the discrepancy.
- The emitted values are step positions `1 + 3j` (the object channel, cell `j = x*7 + y`), copied unchanged to uint8 after a 0..10 range check.
- Direction, color and state are decoded and checked but not emitted. Direction must be 0..3, color 0..5 and state 0..2. Unseen and empty cells must have color 0 and state 0, and walls must be grey.
- Actions, rewards and mission text are not read.
- Episodes are never concatenated. Short episodes are kept as natural records.

## Accepted output

- Primary series: `babyai_bosslevel_object_idx_u8` (uint8, `native_numeric`)
- Samples: 27,144 episodes. All 4,524 episodes of each of the 6 shards.
- Steps: 2,292,889. This reconciles with 339,347,572 leaf values / 148.
- Primary values and bytes: 112,351,561
- Episode length: 1–461 steps, median 69 (3,381 values). 5,797 episodes (21.4%) have fewer than 1,000 values.
- Code shares: empty 0.4095, unseen 0.3574, wall 0.1848, door 0.0194, key 0.0104, ball 0.0093, box 0.0093.
- Strict v2: STRONG. best_bf 5.97 (`zl.field_lz`), gap_pct -26.27. The nearest family is `tr_ood:geonames_altname_iso_lang_length_u8` at fdist 0.2731, and it is not a clone. There were no redundant-series, sibling-clone, fill or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`: re-run by the judge, passed in 64 s. It covers:
  - the self-tests;
  - the local SHA-256 of all 6 shards;
  - an independent per-step re-derivation of every episode, compared byte-for-byte and row-by-row against the index;
  - a check that the manifest totals match.
- Bytes (400 random samples, stdlib only):
  - **Agent cell:** j=27 held only empty, key, ball or box: `{1: 28,974, 5: 2,444, 6: 1,627, 7: 1,741}`. It was never unseen, wall or door. This matches MiniGrid placing the carried object, or nothing, in the agent cell, and confirms the direction-first, x-major layout.
  - **Visibility:** the per-cell unseen share forms a left-right symmetric visibility cone that opens upward from the agent. It is 0.00 at the agent and the cells directly ahead.
  - **Frames:** rendered frames show coherent walls, doors and occlusion. No two consecutive steps were identical.
  - **Diversity:** per-sample zlib ratio p5/p50/p95 was 3.8/6.9/8.5x, mode share 0.39/0.42/0.54, and distinct codes 5/7/7.
  - **Duplicates:** 34 duplicate-hash groups (71 samples, 0.26%). All are 3–10-step episodes scattered across shards, so they are natural procedural coincidences rather than a packaging artefact.
- Rights: I read the pinned card myself (lines 5, 4312–4317 and 4383).
- Credentials and network: none in any script. Build and verify use local files only.
- Novelty: `novelty.py` with the URL and terms babyai/minigrid/jat-* matched only this candidate. `--type symbolic_game_state_grid` found 0 families. Comparable categorical-grid modalities exist (segmentation maps, land cover), so the label is `new_source`, not `new_modality`.
- Minor documentation drift, not blocking: the README's descriptive distribution figures ("1 to about 400 steps", "median about 66", "about 20%") come from the probe test shard. The realized train figures are 461, 69 and 21.4%. The scope figures (27,144 episodes, 112,351,561 bytes) are exact.
