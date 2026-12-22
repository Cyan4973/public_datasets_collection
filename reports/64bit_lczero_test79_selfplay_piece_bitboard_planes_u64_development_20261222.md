# Lc0 test79 self-play piece-occupancy bitboards uint64 development

## Outcome

Accepted `lczero_test79_selfplay_piece_bitboard_planes_u64` on the second judge review, after one repair cycle.

This recipe collects the 12 current-position piece-occupancy bitboards from Leela Chess Zero self-play training records. They are the network's input board state: native 64-bit bitsets with one bit per square.

It is distinct from the accepted 32-bit `lczero_test80_selfplay_mcts_policy_f32`:

| | test80 recipe | this recipe |
|---|---|---|
| run | test80 | test79 |
| tars | test80 | test79 (no file shared) |
| field | float32 `probabilities[]` | uint64 `planes[]` |
| quantity | MCTS policy | board occupancy |

No 64-bit bitset family and no chess board-state family existed at any width, locally or downstream.

**The repair.** The first review found that the plane-major ply order interleaved two players' frames inside each plane block. The client flips the board when black is to move, so lag-1 equality was 0.339 against 0.812 at lag 2, and Strict v2 raised a lag-2 interleave warning. The repair regroups each plane block by the recorded side_to_move byte. Values and counts are unchanged.

## Source and rights

- Source: `https://storage.lczero.org/files/training_data/test79/`, the official Lc0 storage host.
- Tars: four hourly tars spread over the run:
  - `training-run2-test79-20220303-1217.tar`
  - `training-run2-test79-20220322-0717.tar`
  - `training-run2-test79-20220410-0120.tar`
  - `training-run2-test79-20220429-1122.tar`
- Prefix fetch: the server ignores HTTP Range, so the first 80,000,000 bytes of each tar are streamed through `head -c`.
- Pinning:
  - identity: Content-Length, the sha256 of the first 2,000,000 bytes, and Last-Modified/ETag;
  - content: the sha256 of each full prefix.
- License: `training_data/LICENSE.txt` (298 bytes, sha256 `3668939ba431fc3bcc1e216e97041e491dee17bbfe97ab84bd58b135fa5a9333`). It grants ODbL 1.0 for the training-data collection and DbCL 1.0 for its contents. This is the same grant as the accepted test80 recipe.
- Safety: engine self-play only, with no personal data.

## Shape and conversion

- **Natural record:** one self-play game, i.e. one `training.<n>.gz` member, which holds one 8356-byte V6 record per position.
- **Emitted values:** `planes[0..11]` (u64 at record offset 7440): own and opponent pawns, knights, bishops, rooks, queens and king. Words are copied bit-for-bit as little-endian u64.
- **Layout:** `plane_major_stm_grouped`. For each plane p, the sample holds `planes[p]` of the white-to-move records in game order, then `planes[p]` of the black-to-move records. This is a reversible permutation inside one game. Index rows carry `positions`, `positions_stm0` and `positions_stm1`.
- **Excluded:**
  - history planes 13..103, which are in-record copies of earlier positions (0 mismatches over 1.52 M positions);
  - repetition plane 12, a flag;
  - policy, Q/D/M values and visits.
- **Kept as native:**
  - the black-to-move vertical flip;
  - the 580 Chess960 starts (4.1%), which come from the same client, run and representation.
- **Validation:** a game is dropped whole if:
  - gzip or record length fails;
  - version/input_format is not 6/1;
  - a side_to_move byte is not 0/1;
  - the king count is not 1;
  - piece planes overlap;
  - a pawn is on a back rank;
  - one side has more than 16 pieces;
  - the game has fewer than 2 distinct values;
  - its payload duplicates an earlier game.

  More than 1% drops in any tar is fatal.

## Accepted output

- Complete game members: 14,104. Invalid games: 0. Cross-tar duplicates dropped: 3, all in `20220429-1122`.
- Primary samples: 14,100. Games per tar: 3,487 / 3,546 / 3,516 / 3,551.
- Positions: 1,520,227, of which 763,499 are white to move and 756,728 black to move.
- Game starts: 13,520 standard, 580 Chess960.
- Primary values: 18,242,724.
- Primary bytes: 145,941,792.
- Sample size:
  - minimum 36 values;
  - median 1,176 values (98 positions);
  - maximum 5,364 values;
  - 5,360 games (38%) below 1,000 values, as natural short games.
- Distinct values: 216,512. Most common value: 0x0 at 23.96%.
- Aggregate decoded SHA-256: `803e627b1a36675db48182e9e3b0dfab1a61bfb1223540c9ed23b9c5482c3cae`
- Strict v2: STRONG.
  - nearest family: `naif_juno_rec_orbit_spk_mda_records_f64`, fdist 0.546;
  - best_bf: 16.36 (zl.zstd);
  - production gap: -4.62%;
  - mode share: 0.369;
  - interleave, fill, redundant and sibling flags: none.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` gives PASS with no warnings.
- **verify.sh:** I ran it myself. The independent tarfile + `'<104Q'` re-derivation byte-matched all 14,100 samples and printed verify_ok=1.
- **Selftest:** run in `/tmp/autocollect/`, it printed `stm_grouped_order_ok=1`, `reorder_tamper_detected=1`, `tamper_detected=1` and `selftest_ok=1`.
- **Order:** my own ustar walker and record decoder rebuilt the plane → side_to_move → move order from record byte 8276 for 40 random games across all four tars, with exact matches. All index rows have the ceil/floor side-to-move split of a game that alternates strictly from white.
- **Byte statistics** (1,567 spaced samples):
  - kings always have 1 bit; pawns have 0 to 8; queens have up to 2 (promotions);
  - zero shares per plane match the README;
  - lag-1 equality inside each (plane, side) group is 0.812, against 0.339 before the repair;
  - the top byte is nonzero in 16% of values, so the width is honest.
- **Diversity:** all 12,943 games with at least 40 plies are distinct within their first 40 plies. 14,013 of 14,100 final positions are distinct.
- **Rights:** I read LICENSE.txt and checked its sha256. The scripts contain no credentials.
- **Novelty:**
  - `novelty.py --terms` finds only the test80 policy recipe and chesscom u16 families;
  - `--type`, `--instrument` and `--archive` give 0 matches;
  - the downstream le-u64 corpus has no chess or bitset families;
  - `novelty.py --url` crashes with "Invalid IPv6 URL" (a tool bug caused by an existing recipe's URL), so I checked the host by grep instead.
