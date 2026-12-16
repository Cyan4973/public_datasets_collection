# Lc0 test80 self-play MCTS policy float32 development

## Outcome

Accepted `lczero_test80_selfplay_mcts_policy_f32`. The recipe extracts the per-position MCTS root visit-fraction policy targets that the Leela Chess Zero (Lc0) self-play client writes into V6 training records. It reads bounded prefixes of three hourly tars from the test80 training run.

No local or downstream family covers game-engine search statistics. Downstream does hold softmax probability families (`prob_gpt2_softmax`, `prob_dino_attn`). The MCTS visit fractions are distinct from them: they are rationals k/(N-1) with a shared denominator per position, one block per position over a variable number of legal moves (median 29), each block summing to 1. Strict v2 measured the family as STRONG.

## Source and rights

- Source: `https://storage.lczero.org/files/training_data/test80/`, the official Lc0 storage. It lists 13,229 hourly tars, about 9.4 TB in total.
- Tars used (each identity pinned by Content-Length, the sha256 of the first 2,000,000 bytes, and the sha256 of the full prefix):

| Tar | Full size (bytes) | Prefix sha256 (80,000,000 bytes) |
|---|---|---|
| `training-run1-test80-20240415-1217.tar` | 1,620,992,000 | `bf744ce2...c8eeef` |
| `training-run1-test80-20241215-1217.tar` | 1,140,234,240 | `8b56d82e...48de76` |
| `training-run1-test80-20250801-1217.tar` | 716,482,560 | `1bfaefac...69b6` |

- The server ignores Range requests, so `download.sh` streams each tar through `head -c 80000000`.
- License: `training_data/LICENSE.txt` (298 bytes, sha256 `3668939b...a5a9333`, checked by `download.sh`). It grants ODbL 1.0 to the Lc0 training-data collection and DbCL 1.0 to its individual contents. The project blog post (2021-06, "The importance of open data") repeats the grant.
- ODbL attribution and share-alike are carried in the manifest and README. The corpus already accepts ODbL data (the OSM-derived recipes).
- The data is engine self-play output with no personal data.

## Shape and conversion

- Each tar member `training.<n>.gz` is one self-play game: a gzip stream of 8356-byte V6 records (version 6, input_format 1), one per position.
- Words 0..1857 at record offset 8 are the float32 policy vector. Illegal moves carry the exact -1.0 sentinel (0xBF800000).
- For every position, the non-sentinel words are copied bit-for-bit in move-index order, and positions are concatenated in game order. One little-endian float32 sample is written per game.
- Planes, the scalar tail (Q/D/M, visits, played_idx/best_idx, policy_kl) and the dense sentinel fill are not emitted. Visits and the indices are used only for validation.
- A game is dropped whole on any of these:
  - a gzip or size error
  - a version or format mismatch
  - a non-exact sentinel
  - a NaN or a value outside [0,1]
  - a position sum off 1 by more than 1e-3
  - visits below 1
  - an illegal played or best index
  - fewer than 2 distinct values
  - a duplicate payload
- More than 1% dropped games in any tar is fatal. No game was dropped.
- The final member, cut by the prefix boundary, is excluded.

## Accepted output

| Tar | Games | Positions | Values |
|---|---|---|---|
| 20240415-1217 | 3,579 | 389,819 | 10,812,523 |
| 20241215-1217 | 3,605 | 388,369 | 10,917,743 |
| 20250801-1217 | 3,618 | 388,095 | 10,898,939 |
| **Total** | **10,802** | **1,166,283** | **32,629,205** |

- Primary bytes: 130,516,820
- Values per game: minimum 67, 1st percentile 384, 10th percentile 1,357, median 2,889.5, maximum 10,635. 605 games (5.6%) have fewer than 1,000 values; these are natural short games and were not concatenated.
- Global range: 0.0 to 1.0. Exact 0.0 occurs 26 times; exact 1.0 is about 0.02% of values (single-legal-move positions).
- Aggregate sha256: `ed6669ae23d08ddad4dc268638527ce5f133c93bbbb0728dde8725cb5ba0e291`
- Strict v2: STRONG. best_bf 3.32 with top op `zl.range_pack`. Production gap -10.74%. Nearest family `tenx_xenium_v1_transcript_qv_f32` at fdist 0.398 (d_bf 0.50, c_top3 0.57). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/lczero_test80_selfplay_mcts_policy_f32` passed with no warnings.
- **Verify:** I ran `bash verify.sh` myself and it exited 0 with `verify_ok=1`.
  - It re-derived all 10,802 samples through the independent `tarfile` path with a full 1858-word unpack, with 0 dropped games.
  - Counts, index min/max (from the stored float32) and manifest totals all matched.
- **Own re-derivation:** I re-derived 6 random games with my own stdlib parser (`tarfile` + `gzip` + `struct '<1858f'`, dropping -1.0). All 6 match byte for byte.
- **Build log FAIL line:** the "FAIL ... sample bytes differ" line comes from the synthetic tamper self-test (stamp 20990101). It is followed by `tamper_detected=1` and `selftest_ok=1`.
- **Bytes, 8 random games:**
  - each position sums to 1.0000
  - steps are 1/(N-1), for example 1/300 at the opening position
  - top bytes span 0x3A–0x3F, so this is native f32 and not widened codes
- **Homogeneity across tars:** values per position are 27.7, 28.1 and 28.1. The 1.0 rates are 0.030%, 0.024% and 0.022%, and top-byte shares agree to about 0.01.
- **Duplication, 1,200 games / 131k positions:**
  - 97.5% of position payloads are unique; the most common repeat is the single-move [1.0] payload
  - all opening-position payloads and first-3-position prefixes are distinct
  - visits per position run 201–2131
- **Rights:** I fetched LICENSE.txt and the blog post live; they grant ODbL/DbCL to the whole training_data collection. The sha256 pin matches the local copy. No credentials or network calls appear in `build.sh`, `verify.sh` or `lc0_policy.py`.
- **Novelty:**
  - `novelty.py --url storage.lczero.org`: no matches.
  - The lczero/leela/mcts/selfplay terms match only this candidate; "chess" matches only the unrelated chesscom_blitz u16 metadata families.
  - The type, instrument and archive queries return 0 matches each.
  - Labelled `new_source` rather than `new_modality`, because downstream already has softmax probability families at 32 bits.
