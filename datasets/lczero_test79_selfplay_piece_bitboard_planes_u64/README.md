# Leela Chess Zero test79 self-play piece-occupancy bitboards (uint64)

The 12 current-position piece-occupancy bitboards of every position of Leela
Chess Zero (Lc0) self-play games from the **test79** run, as written by the
self-play client into `V6TrainingData` records (`planes[0..11]`). Each value
is a native 64-bit bitset with one bit per board square. One sample = one
self-play game.

## Attribution and license

Contains information from the Leela Chess Zero training data
(<https://storage.lczero.org/files/training_data/test79/>), which is made
available under the Open Database License (ODbL) 1.0.

`https://storage.lczero.org/files/training_data/LICENSE.txt` (298 bytes,
fetched and sha256-checked by `download.sh`) covers the whole
`training_data/` collection:

> This collection of training data for Leela Chess Zero is made available
> under the Open Database License: http://opendatacommons.org/licenses/odbl/1.0/.
> Any rights in individual contents of the database are licensed under the
> Database Contents License: http://opendatacommons.org/licenses/dbcl/1.0/

The accepted `lczero_test80_selfplay_mcts_policy_f32` recipe relies on the
same grant. Keep this notice with any derived extract.

## Relation to the accepted test80 recipe

`lczero_test80_selfplay_mcts_policy_f32` (32-bit) uses **test80** tars and
the float32 `probabilities[]` field. This recipe uses only **test79** tars
(a different run, 2022) and the uint64 `planes[]` field. No source file and
no field is shared. The download script never touches test80.

## Source and scope

- `test79/` lists 1,672 hourly tars, from 2022-02-25 to 2022-05. Most are
  0.7-2.1 GB. Each tar has one directory entry and then `training.<n>.gz`
  members. Each member is one game: a gzip stream of 8356-byte V6 records,
  one per position.
- The server (Cloudflare) answers Range requests with HTTP 200 and the full
  body. `download.sh` therefore streams each tar through `head -c 80000000`,
  the same way as the test80 recipe. An interrupted prefix restarts from
  byte 0.
- Four tars spread over the run: `20220303-1217`, `20220322-0717`,
  `20220410-0120` and `20220429-1122`. Identity is pinned by
  `Content-Length`, the sha256 of the first 2,000,000 bytes, and
  Last-Modified/ETag (recorded in the manifest). The sha256 of each full
  80,000,000-byte prefix (from the 2026-12-22 download) is pinned in
  `download.sh` and the manifest and checked on every run.
- Download: 4 x 80,000,000 bytes, plus `LICENSE.txt`.
- All complete games of the four prefixes are kept. A probe of 4 MB of each
  tar found about 180 games per 4 MB, so the full prefixes should give about
  14,000 games and about 145 MB of output.
- Realized output (2026-12-22 build): 14,104 complete game members, 0 games
  dropped as invalid, 3 dropped as byte-identical duplicates of games in
  earlier tars (all in `20220429-1122`), so **14,100 samples**, 1,520,227
  positions (763,499 white to move, 756,728 black to move), 18,242,724
  uint64 values, **145,941,792 bytes**. Per tar:
  3,487 / 3,546 / 3,516 / 3,551 games. History-plane mismatches: 0 positions
  of 1.52 M.

## Record layout (V6, 8356 bytes, little-endian)

| offset | field |
|---|---|
| 0 | u32 version (must be 6) |
| 4 | u32 input_format (must be 1: classic planes, no canonicalisation) |
| 8 | f32 probabilities[1858] |
| 7440 | u64 planes[104] = 8 history steps x 13 planes, then unused |
| 8272 | u8 castling x4, side_to_move, rule50, invariance_info, dummy |
| 8280 | 15 x f32 Q/D/M/plies_left/result values |
| 8340 | u32 visits, u16 played_idx, u16 best_idx, f32 policy_kl, u32 reserved |

`planes[0..5]` hold the side to move's pawns, knights, bishops, rooks, queens
and king. `planes[6..11]` hold the same for the opponent. `planes[12]` is the
repetition flag. `planes[13..103]` repeat this layout for earlier positions.
Bit i is square i, with a1 = bit 0 and h8 = bit 63. In 13,520 of the 14,100
kept games the first record is the standard initial position: `0xff00, 0x42,
0x24, 0x81, 0x10, 0x8, 0xff000000000000, 0x4200000000000000, ...`.

**Fischer-random starts (kept).** The other 580 games (4.1%) begin from
Fischer-random (Chess960) positions with shuffled back ranks: all 32 pieces,
white to move. They come from the same client, run and record format, and
use the same representation, so they are kept. `ingest_stats.json` counts
them under `game_start_kinds`.

**Black-to-move flip (kept as native).** When black is to move, the client
mirrors the board vertically (byte-reverses each u64) and swaps colours, so
the side to move always "plays up". This is the representation the network is
trained on. The recipe keeps it unchanged.

## Conversion and layout choice

For each game with N positions, the sample is `12 x N` uint64 words in
**plane -> side to move -> move** order (`layout = plane_major_stm_grouped`):

```
for p in 0..11:                 # piece plane
  for s in (0, 1):              # side_to_move byte at record offset 8276
    for r in game order with side_to_move[r] == s:
      emit planes[r][p]
```

So a sample is `[p0: white-to-move records..., p0: black-to-move records...,
p1: white-to-move..., p1: black-to-move..., ...]`. The words are copied
bit-for-bit; this is a permutation of the record order and no value is
created, dropped or altered. Each index row records `positions`,
`positions_stm0` and `positions_stm1`, so the original ply order can be
restored. All kept games alternate side to move strictly (white first), so
the white group has `ceil(N/2)` records and the black group `floor(N/2)`.

Why this order rather than native record order (12 words per position,
interleaved):

- The 12 planes are one quantity, a piece-occupancy bitboard, indexed by a
  piece-type axis. That axis acts like the band axis of a multi-band raster.
  Plane-major is the band-sequential (CHW) form of that tensor. It
  de-interleaves the piece-type axis inside one sample instead of leaving a
  stride-12 interleave. This follows the repository rule to de-interleave
  multi-component records.
- The planes are not split into 12 series. Own and opponent planes of the
  same piece type are mirror-symmetric regimes, so splitting would create
  sibling clones. Each per-plane stream would also be about 100 values per
  game, far below the median floor.
- Side-to-move grouping. Because of the black-to-move flip, a plane block in
  ply order alternates between the two players' own-perspective piece sets:
  white's pieces unflipped on white-to-move plies, black's pieces mirrored
  on black-to-move plies. On the previous plane-major ply-order build the
  value one step back was equal only 33.9% of the time, against 81.2% two
  steps back (a stride-2 interleave). Grouping each plane block by the
  recorded side_to_move byte de-interleaves that axis: inside each group,
  lag-1 equality is 81.2%. The repository's Strict v2 lag-2 interleave
  warning is gone, and the mode share is unchanged.
- Temporal redundancy between frames. Own planes at ply t+1 equal
  mirror(opponent planes at ply t) for 97.0% of position/plane pairs
  (8,766,761 of 9,036,924 measured over the four prefixes): the side that
  just moved becomes the opponent, seen from the other side of the board.
  This is natural redundancy of the side-to-move frame, kept as it is. It
  is different from the history planes 13..103, which are literal copies
  inside each record and are excluded.

The planes do differ in sparsity. Kings always have one bit set. Pawn
bitboards have up to 8 bits. Queen, rook, bishop and knight planes are often
0x0 late in a game, after captures. Realized zero shares per plane (own /
opponent): pawns 6.9% / 6.9%, knights 41.2% / 40.5%, bishops 33.7% / 33.2%,
rooks 18.8% / 18.5%, queens 44.3% / 43.6%, kings 0%. Over all values, 0x0 is
the most common value at 24.0%, far below the 80% fill warning; the next ones
are single-bit king squares (0x200000000000000, 0x2, 0x8, 0x10, about 2.4%
each). There are 216,512 distinct values in 18.2 M values.

**Excluded fields.**

- History planes 13..103 are exact mirrored, colour-swapped copies of the
  previous positions' planes 0..11 (0 mismatches in 74,440 probe positions).
  `build` counts any mismatch in `ingest_stats.json`.
- The repetition plane 12 is a flag.
- Policy, Q/D/M values and visits are other quantities. The policy is
  collected by the test80 recipe in its own run.

## Validation and missing values

There are no missing values. A 0x0 bitboard (no piece of that type left) is
a real value. A game is dropped whole, and counted in
`filtered/<id>/ingest_stats.json`, on any of these:

- gzip error
- decompressed size not a positive multiple of 8356
- version/input_format other than 6/1
- side_to_move byte not 0/1
- a king plane without exactly one bit
- overlapping piece planes
- a pawn on rank 1 or 8
- more than 16 pieces for one side
- fewer than 2 distinct values
- a payload identical to an earlier game

If more than 1% of the games in any tar are dropped, the build fails. The
member cut by the prefix boundary is excluded. A probe of 720 games had no
drops.

`verify.sh` re-derives every sample independently. It walks the tar with
Python `tarfile`, unpacks all 104 planes per record with
`struct.unpack('<104Q')`, and regroups by plane and recorded side_to_move
byte with list comprehensions, which is a
separate path from the build's ustar walker and per-word gather. It then:

- byte-compares each sample with the re-derived payload
- checks index fields (including `positions_stm0`, `positions_stm1` and
  `layout`), and min/max from the stored uint64
- checks the manifest `sample_count`/`total_size_bytes` and the drop budget
- checks for duplicates
- checks that the most common value covers less than 80%
- checks the floors (median of at least 1,000 values per game) and stray files

`scripts/lc0_bitboards.py selftest` runs both paths on a synthetic tar. The
tar has the initial-position bitboards, a black-to-move mirrored position,
two 5-position games (side to move 0,1,0,1,0 and 1,0,1,0,1, the second
proving the recorded byte is used rather than the index parity), a truncated
final member, a missing king, overlapping pieces, a pawn on
rank 1, a wrong input_format, a length that is not a multiple of 8356, broken
gzip and a duplicate. The self-test checks the exact word order (for each plane: r0, r2, r4, then
r1, r3), the `positions_stm0`/`positions_stm1` index fields, and that verify
rejects both a tampered word and the same values written in ply order.

## Sample size

Games end by adjudication or resignation, so many are short. The probe
median was 98 positions, which gives 1,176 values per game. In the realized
build the median is also 1,176 values (98 positions); 5,360 of 14,100 games
(38%) have fewer than 1,000 values, the minimum is 36 values (3 positions)
and the maximum 5,364 values (447 positions). Games are natural records and are never concatenated or trimmed.

## Files

- `download.sh`: license and bounded tar prefixes, with identity and semantic checks
- `build.sh`: self-test, then build the samples and the index
- `verify.sh`: independent re-derivation
- `scripts/lc0_bitboards.py`: build / verify / check / selftest
