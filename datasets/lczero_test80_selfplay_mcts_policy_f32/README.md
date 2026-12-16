# Leela Chess Zero test80 self-play MCTS policy targets (float32)

Per-position MCTS root visit-fraction policy targets over the legal moves, as
written by the Leela Chess Zero (Lc0) self-play client into V6 training
records of the **test80** run. One sample = one self-play game.

## Attribution and license

Contains information from the Leela Chess Zero training data
(<https://storage.lczero.org/files/training_data/test80/>), which is made
available under the Open Database License (ODbL) 1.0.

`https://storage.lczero.org/files/training_data/LICENSE.txt` (fetched and
sha256-checked by `download.sh`):

> This collection of training data for Leela Chess Zero is made available
> under the Open Database License: http://opendatacommons.org/licenses/odbl/1.0/.
> Any rights in individual contents of the database are licensed under the
> Database Contents License: http://opendatacommons.org/licenses/dbcl/1.0/

The same grant is in the project blog post
<https://lczero.org/blog/2021/06/the-importance-of-open-data/>. ODbL asks for
attribution and share-alike for publicly used adapted databases. Keep this
notice with any derived extract. The OSM/ODbL recipes already in the corpus
are the precedent for this license.

## Source and scope

- `test80/` holds 13,229 hourly tars (about 9.4 TB). The non-empty ones run
  from 2024-04-01 to 2025-09-24. Each tar has one directory entry and then
  `training.<n>.gz` members. Each member is one game: a gzip stream of
  8356-byte `V6TrainingData` records, one per position.
- The server (Cloudflare) advertises `accept-ranges` but answers Range
  requests with HTTP 200 and the full body. `download.sh` therefore streams
  each tar through `head -c 80000000` and keeps only that prefix. A prefix
  cannot be resumed, so an interrupted fetch restarts from byte 0.
- Three tars spread over the run: `20240415-1217`, `20241215-1217` and
  `20250801-1217` (full sizes 1.62 GB, 1.14 GB and 0.72 GB). Identity is
  pinned by `Content-Length` and the sha256 of the first 2,000,000 bytes. The
  full-prefix sha256 is written to `downloads/<id>/prefix_sha256.tsv`.
- Download: 3 x 80,000,000 bytes, plus the 298-byte `LICENSE.txt`.
- Full-prefix sha256 values are pinned in `download.sh` and in the manifest.
- Realized output: 10,802 games, 0 dropped (3,579 + 3,605 + 3,618 per tar),
  1,166,283 positions, 32,629,205 float32 values, 130,516,820 bytes.
  Values per game: median 2,889.5, 10th percentile 1,357, minimum 67,
  maximum 10,635. 605 games (5.6%) have fewer than 1,000 values. These are
  short games, kept as they are and never concatenated.

## Record layout (V6, 8356 bytes, little-endian)

| offset | field |
|---|---|
| 0 | u32 version (must be 6) |
| 4 | u32 input_format (must be 1) |
| 8 | f32 probabilities[1858]; -1.0 (0xBF800000) = illegal move |
| 7440 | u64 planes[104] |
| 8272 | 8 x u8 castling / side-to-move / rule50 / invariance / dummy |
| 8280 | 15 x f32 root/best/played/orig Q, D, M, plies_left, result_q/d |
| 8340 | u32 visits |
| 8344 | u16 played_idx, u16 best_idx |
| 8348 | f32 policy_kl |
| 8352 | u32 reserved |

## Conversion

For each record, the 1858 policy words that are not exactly 0xBF800000 are
the legal moves. They are copied bit-for-bit in move-index order, and
positions follow game order. The dense vector is about 98% sentinel fill and
is never emitted. The kept values are `child_visits / (visits - 1)`. Almost every legal
move has at least one visit, so the values are rationals with a shared
denominator per position, many exact repeats (1/(N-1)), and a sum of 1 per
position. Exact 0.0 occurs only 26 times, in 19 games (legal moves left
unvisited). Exact 1.0 is about 0.02% of the values (single-legal-move
positions).

## Validation and missing values

A game is dropped whole, and counted in `filtered/<id>/ingest_stats.json`,
on any of these:

- gzip error
- decompressed size not a multiple of 8356
- version/input_format other than 6/1
- a non-legal word that is not exactly the sentinel
- a kept value that is NaN or outside [0,1]
- a per-position sum off 1 by more than 1e-3
- a position with no legal entries
- visits < 1
- played_idx or best_idx not a legal entry
- fewer than 2 distinct values
- a payload identical to an earlier game

If more than 1% of the games in any tar are dropped, the build fails. The
member cut by the prefix boundary is excluded.

`verify.sh` re-derives every sample independently. It walks the tar with
Python `tarfile` and unpacks all 1858 words per record, which is a separate
code path from the build's ustar walker and top-byte gather. It then:

- byte-compares each sample with the re-derived payload
- checks index fields, and min/max from the stored float32
- checks the manifest `sample_count`/`total_size_bytes` and the drop budget
- checks for duplicates, the floors, and stray files

`scripts/lc0_policy.py selftest` runs both paths on a synthetic tar. The
synthetic tar has a truncated final member, sentinel and misalignment
hazards, a negative value, a wrong format, a corrupted sentinel, a
single-value game and a duplicate. The self-test also checks that verify
detects a tampered sample.

## Files

- `download.sh`: license and bounded tar prefixes, with identity and semantic checks
- `build.sh`: self-test, then build the samples and the index
- `verify.sh`: independent re-derivation
- `scripts/lc0_policy.py`: build / verify / check / selftest
