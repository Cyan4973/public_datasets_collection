# KataGo ZhiziGo self-play value-target int8 development

## Outcome

Accepted `modelscope_zhizigo_katago_selfplay_territory_ownership_targets_i8` after repair cycle 1 of 2.

The recipe collects native int8 spatial value targets written by the KataGo self-play engine into its training files. They come from the ZhiziGo self-play data published on ModelScope as `sigmoid/KataGo_ZhiziGo_selfplay`.

This is the first Go material in the corpus. The closest analogues are the accepted Lc0 chess self-play recipes, `lczero_test79_selfplay_piece_bitboard_planes_u64` and `lczero_test80_selfplay_mcts_policy_f32`, at other widths and with other quantities. The novelty kind is `new_source`.

The repair changed only verification and documentation; the sample bytes are byte-identical to the first build. The repair covered:
- decoding of the on-board mask;
- enforcement of zero off-board cells;
- index fields for the board-size mix;
- documentation of the three meanings of 0;
- pinning of `selfplay_zhizi.cfg`;
- corrected license notes.

## Source and rights

- **Source:** ModelScope dataset `sigmoid/KataGo_ZhiziGo_selfplay` (about 100 GB, 15 per-model tars). The recipe uses the 14 `zzb28c512n*` tars, one per private ZhiziGo `b28c512nbt` net. The `b40c768nbt` tar is excluded.
- **Acquisition:** HTTP range GETs of the first 4 regular-file members of each tar, each fetched with its ustar header. Each member is pinned by offset, size, sha256 and row count in `scripts/members.tsv`. Each tar is re-checked against the API tree (Size and LFS Sha256). Signed CDN URLs are resolved at run time.
- **Download:** 58,317,010 bytes in total, including LICENSE, README.md and `selfplay_zhizi.cfg`.
- **License:** MIT.
  - LICENSE file: sha256 `694fb546…3c79f05e`, "Copyright (c) 2026 hzyhhzy & zhizigo.com".
  - README front matter: `license: MIT License`.
  - ModelScope dataset-level API field: `License = MIT License`.
  - The repo contains no code, so the grant is read as covering the data files. The "Software" wording is noted as the weak point.
- **Safety:** engine-generated games only; no personal data.

## Shape and conversion

- **Natural record:** one KataGo `tdata/<16-hex>.npz` file, 1,111–5,000 positions.
- **Decode:**
  - Member `valueTargetsNCHW`: npy `'|i1'`, C order, shape (N,5,19,19).
  - For each row r, the 361-value slice of channel c is copied unchanged, in stored row order.
  - The on-board plane (channel 0 of `binaryInputNCHWPacked`, `'|u1'` (N,22,46), MSB-first) must be a top-left w x h rectangle with 7 ≤ w,h ≤ 19, and every off-board target cell must be 0.
- **Series:**
  - `katago_final_area_territory_target_i8` (C4): `clampToRadius120(scoring*120)`, values in [-120,120], mostly ±120 and 0. Fractional levels come from TERRITORY scoring and tax rules, which the config randomizes per game.
  - `katago_future_board_stones_plus8_i8` (C2): the stones 8 turns later, from the side-to-move perspective, in {-1,0,1}.
- **Not emitted:**
  - C0 equals C4/120 in about 93% of rows.
  - C1 is almost always 0.
  - C3 is C2 at another horizon.
- **Board sizes:** drawn per game by the pinned config. 69.0% of rows are 19x19, 25.8% smaller square and 5.2% rectangular. 8.89% of values are off-board padding.
- **Meanings of 0:**
  - an empty or neutral point;
  - an all-zero row with no target (11–17% of rows);
  - off-board padding.

## Accepted output

| series | samples | values (= bytes) | min / median / max sample | aggregate SHA-256 |
|---|---|---|---|---|
| `katago_final_area_territory_target_i8` | 56 | 86,797,035 | 401,071 / 1,805,000 / 1,805,000 | `9bcccab7bfff7e306dd1fae1ef83533fedc112e66b81b880946a761dd8563bdd` |
| `katago_future_board_stones_plus8_i8` | 56 | 86,797,035 | 401,071 / 1,805,000 / 1,805,000 | `0be539ccd555cb156a234f499f56a392422eb6693ff5f678cd7f8d74f7946d97` |

- Primary total: 112 samples, 173,594,070 bytes, 240,435 positions.
- Board mix: 165,991 / 62,030 / 12,414 rows (19x19 / smaller square / rectangular).
- Off-board values: 7,718,711 per series, all verified to be 0.
- Strict v2: STRONG.
  - C4: best_bf 55.84 (`zl.delta_int`), gap -28.07%, nearest `tr_train:dt_analysis_i8` at fdist 0.457.
  - C2: best_bf 26.02 (`zl.tokenize_numeric`), gap -50.27%, nearest `bitnet_mlp_proj_ternary_i8` at fdist 0.445.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Reproducibility:** `verify.sh` re-run by me and passed. It uses an independent zip/zlib/regex-npy decoder, byte-compares every sample, and checks the pinned board-mix and padding totals and the manifest totals. `build.sh` and the Python scripts make no network calls and use no credentials.
- **Bytes unchanged:** Strict v2 metrics are identical across the pre- and post-repair runs.
- **Own decode (stdlib zipfile/ast) of several npz files, including the `_fd14` tar and the file with the lowest 19x19 share (11.6%):**
  - The value histograms match the claims.
  - C2 keeps current stones with the same sign in 99.3% of cases.
  - Future own stones lie on positive C4 territory in 86–89% of cases.
  - 0 non-zero padding cells.
  - C4 equals 120×C0 in about 93% of rows.
  - Cross-file duplication: 5 of 25,657 non-trivial C4 maps and 1 of 172,010 C2 maps are shared.
- **Within-game repetition:** C4 repeats the final map with sign flips across a game's rows. This is native KataGo structure, documented in the README, not a recipe artifact.
- **Rights:** I read the LICENSE and README myself and confirmed the ModelScope API License field with a metadata probe.
- **Novelty:** `novelty.py` (terms, `--vocabulary`, type/instrument/archive) shows no Go, KataGo or ModelScope material locally, in the registry, the ledger or downstream.
