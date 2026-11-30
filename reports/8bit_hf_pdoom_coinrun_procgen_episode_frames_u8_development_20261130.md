# p(doom) CoinRun Procgen episode-frame uint8 development

## Outcome

Accepted `hf_pdoom_coinrun_procgen_episode_frames_u8`: rendered 64x64 RGB observation frames of the OpenAI Procgen CoinRun platformer, from random-agent rollouts. Each primary sample is one native `uint8` tensor `[T, 64, 64, 3]`, one per published ArrayRecord record.

This is the corpus's first game-engine render family. The 8-bit RGB image and video modality itself already exists: `cifar10_pixels_u8`, `met_open_access_paintings_u8`, `blender_open_movies_yuv420_u8` (CG animated film), and downstream `davis17_*`. So the novelty is a new generating source (a procedural 2-D sprite compositor driven by a random policy), not a new modality. Measured breadth (zlsim): OK. The nearest family is 0.113 away (`physionet_wearable_exam_stress_e4_acc_i8`), with loss 0.18.

## Source and rights

- Source: Hugging Face `p-doom/coinrun-dataset`, revision `aaf8f4c8a77c6059ace243a1e4838ece7eb4fdd1`. It is the Jasmine world-model data release (Mahajan, Nguyen, Srambical, Bauer, 2025).
- Resources (size and SHA-256 pinned):
  - `test/data_0000.array_record`: 10,551,296 B, `4dadbb51…db269a`
  - `test/data_0001.array_record`: 10,092,544 B, `bb9e9eec…eeb796`
  - `metadata.json`: 963,841 B
  - the dataset card `README.md`
  - Procgen `ASSET_LICENSES.md` at commit `37b521db`
- License: CC0 1.0. The dataset card at the pinned revision declares `license: cc0-1.0` and `**License:** CC0 1.0` for the whole CoinRun dataset.
- Rendered art: Procgen assets are Kenney CC0 sprites plus backgrounds under CC0, CC-BY 3.0/4.0 and OGA-BY 3.0, all permissive. The recipe README reproduces the full attribution list, and `download.sh` keeps the pinned asset-license file next to the data.

## Shape and conversion

- **Records.** The ArrayRecord shards are Riegeli files. Each one holds a signature chunk, 100 one-record zstd simple chunks, a footer index, padding, a postscript, and a trailing padding chunk. Each record is a pickled `{raw_video, sequence_length, actions}`.
- **Decoder.** `scripts/coinrun_ar.py` is pure standard library plus the `zstd` CLI:
  - It strips the 24-byte block header at every 64 KiB boundary and checks each header's previous/next pointers.
  - It decompresses the sizes and values blocks.
  - It walks each pickle with `pickletools.genops`, never unpickling it.
  - It writes the `raw_video` bytes unchanged.
- **Integrity.** In all 200 records `raw_video` is exactly `T*12288` bytes, so nothing is trimmed. The `actions` array is not emitted.
- **Record boundaries.** Records are the publisher's consecutive chunks of up to 160 frames within an episode. A 1000-step timeout yields 6x160 + 40, which explains the 21 records with T=40. Episode IDs are not stored, so the published record is the natural boundary. Nothing is concatenated or re-split.

## Accepted output

- Primary samples: 200 (100 per shard)
- Frames: 28,812 (14,354 + 14,458). Per-shard mean T is 143.54 and 144.58, exactly matching `metadata.json`.
- T distribution: 160 for 169 records, 40 for 21 records, and one record each at 36, 43, 57, 59, 91, 106, 121, 125, 137 and 157
- Primary values and bytes: 354,041,856
- Minimum, median and maximum sample: 442,368 / 1,966,080 / 1,966,080 values
- Value range: 0..255. Distinct values per sample: 138-255.
- Exact-duplicate records: 0. Constant frames: 0. Identical adjacent frame pairs: 1,647 of 28,612.
- Aggregate decoded SHA-256 (samples concatenated in index order): `3374cb3ef1ab37f491585b0e4893d44b06be3d1bb99b982a1e0ad00b3f3acc6b`
- Download: about 21.6 MB

## Judge checks

- `python3 tools/autocollect/gate.py staging/hf_pdoom_coinrun_procgen_episode_frames_u8` passed with no warnings.
- I ran `bash verify.sh` myself: `verify ok samples=200 total_bytes=354041856 exact_duplicates=0`. Verify navigates postscript → footer → chunk offsets, a different path from build's sequential walk. `build.sh` reads local files only, and there are no network calls in build, verify or the decoder.
- Bytes, checked with stdlib Python (scratch under `/tmp/autocollect/`):
  - Per-channel means differ by level, and no value dominates (top value at most about 17%).
  - A 12-frame contact sheet from 12 samples renders clean CoinRun scenes (agent, crates, tiles, varied parallax backgrounds). That confirms the interleaved RGB order and the 64x64 geometry.
  - Inside an episode, the frame difference across a record boundary is the same as inside a record; after each T<160 tail it jumps. That confirms the episode-chunk interpretation.
  - Per record, 65-100% of frames are distinct (median 91%). Across the set, 25,085 of 28,812 frames are distinct, from about 32 episodes.
  - zlib-6 ratio: 5.4-35.5 (median 15.5).
- Rights: I read the downloaded dataset card (CC0) and ASSET_LICENSES.md (all permissive) myself. No credential strings in any script, and no personal data.
- Novelty: `novelty.py --url` (HF dataset and Procgen raw URL) found same-host matches only. Term searches (coinrun, procgen, p-doom, jasmine, array_record, riegeli, atari, minigrid, crafter) found nothing in recipes, the registry, the ledger or downstream. `--type/--instrument/--archive` returned 0/0/0. I relabelled the scout's `new_modality` as `new_source`, because 8-bit RGB imagery families already exist.
- Volume: the full test split (6 shards, about 1.06 GB decoded) would exceed the 1 GB cap. Two complete pinned shards give 354 MB, well above the ~100 MB downstream sub-sample. 200 samples is well above the ~50 desirable.
