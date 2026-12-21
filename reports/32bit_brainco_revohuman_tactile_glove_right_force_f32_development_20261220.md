# BrainCo RevoHuman right-glove tactile force float32 development

## Outcome

Accepted `brainco_revohuman_tactile_glove_right_force_f32`. It is the first tactile-glove family in the corpus: full-episode force arrays from the right-hand BrainCo PTV1 full-finger tactile glove (241 taxels), worn during bimanual human dexterous-manipulation demonstrations. Values are in newtons, sampled at about 215 Hz, and stored as native float32.

The nearest local materials are:
- `physionet_pmd_vista_fsa_pressure_map_u16`: a 64×32 in-bed pressure mat, integer counts at 1 Hz, from people lying still.
- `physionet_gaitndd_fsr_foot_force_i16`: one FSR channel per foot.
- `dataverse_mst_phri_robot_handle_force_torque_f64`: dense, smooth force/torque.

This family is a sparse multi-taxel hand-contact array recorded during active manipulation. A comparable pressure-array modality already exists at 16 bits, so the novelty is labelled `new_source`.

## Source and rights

- Source: Hugging Face `BrainCoTech/BrainCo-CoMaR-RevoHuman`, pinned at commit `f7fb36d40e621c621c76dab4bfc1b633e756ac17` (99 task folders, 9,447 episode MCAPs; the release is still growing).
- Format: ROS 2 MCAP, profile ros2, with zstd non-image chunks and CDR `revohuman_msgs/msg/TactileArray` messages. FORMAT.md (sha256 `49cd06a9…`) defines `/revohuman/pair/tactile_{side}` as "`data[241]`, float32, force per tactile point in N".
- License: CC BY 4.0. The dataset card README.md (sha256 `66174dc1…`, section "License") says: "The license covers every file in this repository: the episodes, …" and "You may use the data for any purpose, including commercial purposes". Each MCAP's episode metadata also records `license = CC-BY-4.0`.
- Attribution: "BrainCo CoMaR RevoHuman, by BrainCo, licensed under CC BY 4.0. https://huggingface.co/datasets/BrainCoTech/BrainCo-CoMaR-RevoHuman"

## Shape and conversion

Episode selection: one episode per task folder, the lower-median MCAP by (LFS size, path). `episodes.tsv` pins, per episode:
- the MCAP size and LFS sha256;
- the annotation JSON git blob SHA-1;
- `summary_start`, plus the summary-section size and sha256;
- the tactile_right channel id and its Statistics message count;
- the tactile chunk count and bytes.

Download: `download.sh` range-fetches only the zstd Chunk records that carry the tactile_right channel: 12,857 chunks, 530,937,645 bytes. Image chunks are never fetched. Each chunk is validated by opcode, record length, decompressed size and CRC32. Whole-file LFS sha256 values cannot be checked without full files. Identity rests on the commit-pinned URLs, the summary sha256 (which covers every chunk offset and length), the per-chunk CRCs, and the git-blob-pinned annotation JSON, which cross-references the MCAP sha256.

Build: `build.sh` decodes the chunks with Python 3.14's stdlib `compression.zstd` and parses CDR. It requires:
- CDR little-endian encapsulation;
- `frame_id == revohuman_pair`;
- `count == 241` on every frame;
- `header.stamp == log_time`;
- decoded frame count == MCAP Statistics count.

NaN, ±Inf and negative forces are fatal; none occur. Frames are sorted by log_time (0 duplicate stamps). Each frame's 964 raw bytes are copied unchanged and written frame-major as one file per episode, shape frames × 241.

Exclusion: one pinned episode, `reposition_remote_in_hand_for_button_press/episode_000238` (3,518 frames), has an all-zero right-glove stream. It is excluded under the single documented rule and listed in `build_stats.json`. verify.sh re-derives it and fails unless it is all zero.

Not emitted: the left glove (a symmetric sibling), joint states, IMU, poses, tf and all video.

## Accepted output

- Samples: 98 (98 of the 99 pinned tasks)
- Frames: 595,601 (1,226 to 67,430 per sample, median 3,972; 5.7 to 314 s)
- Primary values: 143,539,841
- Primary bytes: 574,159,364
- Median sample: 950,022 values per the gate (957,252 per verify, which takes the upper middle value)
- Sample sizes: 1,181,864 to 65,002,520 bytes (median 3,829,008)
- Overall zero fraction: 0.99128. Per sample: 0.96739 to 0.99967 (median 0.99503)
- Nonzero values: 1,251,649 in total; per sample 333 to 234,220 (median 4,634)
- Per-sample peak force: 0.087 to 10.08 N
- Distinct sample sha256 values: 98 of 98

## Judge checks

- Mechanics: `python3 tools/autocollect/gate.py staging/brainco_revohuman_tactile_glove_right_force_f32` gave PASS with no warnings.
- Reproducibility: I ran `bash staging/…/verify.sh` myself; exit 0 in about 21 s, with 98 `ok task=` lines plus `excluded-ok` for the all-zero episode, and `verify: ok`. build.sh and the scripts make no network calls (checked by grep), and verify's inline CDR parser is independent of the build's decoder. Local README.md and FORMAT.md hashes match the pins.
- Bytes: I read 16 samples with my own `array`/`struct` scripts.
  - All 228,608 nonzero values equal `float32(k/1000)` exactly: 0 off-grid, no -0.0, NaN, Inf or negative values.
  - Minimum nonzero is 0.004 to 0.014 N; distinct mN codes per sample range from 91 to 3,317.
  - The implied rate is 213.7 to 216.5 Hz, and 5 to 103 of the 241 taxels are active per episode.
  - Width is honestly used: the f16-exact share is 0.3%, the nonzero low byte has 6.3 bits of entropy, and trailing-zero mantissa bits fall off geometrically.
  - Some consecutive frames repeat byte-for-byte, mostly all-zero frames. This is native publisher output.
- Homogeneity: I parsed all 99 summaries. They share one TactileArray schema hash, identical channel metadata and 21 channels each. The card names one glove (PTV1) and one hand model (41f875bf).
- Fill warning (mode_share 0.9985): justified.
  - Exact 0.0 is the sensor's native no-contact reading.
  - Dropping zeros would create a selector-gap stream, and cropping would be preparation.
  - The same-width precedent `esacci_fire_modis_grid_burned_area_f32` was accepted with 98.68% zeros and 1.64M nonzero values, against 1.25M here.
  - Eight samples have under 1,000 nonzero values (e.g. `staple_paper_with_stapler`, 341). They are kept as genuine light-contact natural records.
- Rights: I read the License section of the pinned card myself. The CC BY 4.0 grant explicitly covers the episodes. No credentials appear in any script, and no personal data is emitted (video is never downloaded).
- Novelty: `novelty.py --terms` matched only this candidate; the downstream "glove" hits are GloVe word embeddings. `--type`, `--instrument` and `--archive` each returned 0. `--url` crashed with "Invalid IPv6 URL" on an existing corpus URL (a tooling bug), so I grepped `datasets/` and `staging/` manifests for BrainCoTech and revohuman instead: only this recipe matched, and the registry has no match.
- Strict v2: STRONG. The nearest family is `esacci_fire_modis_grid_burned_area_f32` at fdist 0.5207 (d_bf 1.15); best_bf 431.8 via `zl.sparse_num`; gap_pct +30.0, so production beats the depth-3 oracle. No redundant series, sibling clones or interleave warnings.
