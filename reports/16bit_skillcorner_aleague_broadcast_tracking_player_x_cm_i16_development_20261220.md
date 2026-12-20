# SkillCorner A-League broadcast tracking, player pitch-x int16: development report

## Outcome

Accepted `skillcorner_aleague_broadcast_tracking_player_x_cm_i16`. It is built from the SkillCorner Open Data repository, pinned to commit `4340d274572876239c154c90bc507a9b3250a656` (2026-09-14).

The family holds broadcast computer-vision tracking of professional football players: the pitch-length (x) coordinate of each player, at 10 fps, stored as exact signed centimetres.

- **Nearest local material:** `figshare_dfl_bundesliga_position_tracking_f32`, at 32 bits.
- **How this family differs:** different provider; different acquisition (broadcast video with vendor extrapolation, against in-stadium optical TRACAB); different league and frame rate; exact int16 lattice.
- **Novelty label:** new content in an existing modality (football player positions). It is the first sports tracking at 16 bits.

## Source and rights

- **Source:** GitHub `SkillCorner/opendata`, released jointly by SkillCorner and PySport.
- **Tracking files:** `data/matches/<id>/<id>_tracking_extrapolated.jsonl` for the 20 matches listed in `data/matches.json`. They are git-LFS objects fetched from `media.githubusercontent.com` at the pinned commit: 85,550,410–102,030,769 bytes each, 1,823,448,331 bytes in total.
- **Pinning:** the per-file size and LFS sha256 oid are pinned in `sources.tsv`, as are the size and sha256 of each `<id>_match.json`.
- **Licence:** MIT. The root `LICENSE` reads "Copyright (c) 2020 SkillCorner. https://skillcorner.com" (sha256 `3384cc66…c6eb`).
- **Licence coverage:** the data files are committed to the same repository, and GitHub reports the repository licence as MIT. The upstream README describes the data as "open sourced" and asks users to credit SkillCorner. SkillCorner's separately hosted bodypose release (Hugging Face `SkillCorner/opendata-bodypose`) is also MIT-tagged.
- **Personal data:** the tracked people are professional players in broadcast league matches. Samples and index carry only opaque numeric ids. `match.json` (names, birth dates) is used only to check that every tracked id is a lineup player.

## Shape and conversion

- **Natural record:** one player's complete track within one match, in frame order, period 1 then period 2. The period boundary index is recorded in the sample index.
- **Gaps:** gaps within a period are global, with all 22 players absent for 7–138 s (consistent with replays or untracked stretches). They are kept unfilled, and their count is recorded per track.
- **Conversion:** `player_data[].x` (metres, at most two decimals) becomes `round(x*100)`, stored as little-endian int16. This is exact on the published 0.01 m lattice and is checked independently with Decimal arithmetic.
- **Not emitted:** y (the symmetric sibling), the ball (object 55), possession, the camera footprint polygon and `is_detected`.
- **Extrapolated positions:** 43.2% of values are SkillCorner's own extrapolations for off-camera players, published as part of the `tracking_extrapolated` product. The recipe does no imputation or smoothing of its own.
- **Exclusions:** two tracks under 1,000 values (374 and 324 values, late substitutes) were dropped, not concatenated. No x is null in the source.

## Accepted output

- Matches: 20, all from competition edition 870 (A-League 2024/2025).
- Primary samples: 621 (28–32 per match).
- Primary values: 19,334,288.
- Primary bytes: 38,668,576.
- Sample length: minimum 1,480, p10 8,159, median 36,530, maximum 48,542 values.
- Value range: -6,012 .. 6,351 cm; 0.016% of values lie more than 3 m beyond the goal line.
- Detected fraction: 0.568 overall; per track from 0.097 to 0.891.
- Track coverage: 428 tracks cover both periods, 17 period 1 only, 176 period 2 only.
- Strict v2: OK. Best brute-force ratio 5.99 (`zl.range_pack`), production gap -3.62%. Nearest family is `freeair_anomaly_tenth_mgal_i16` (fdist 0.339, d_bf 0.41, c_top3 0.68). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself (exit 0, 46 s). It re-hashed all downloads and rebuilt all 621 tracks byte for byte, using Decimal parsing and `struct '<h'`. The index fields and the manifest counts matched.
- **Local build:** `build.sh` and `verify.sh` contain no network calls. No credential patterns appear in any script.
- **Bytes, all 621 samples decoded with struct:**
  - Frame-to-frame changes form a smooth symmetric distribution; zero changes are 3.4% of frames.
  - The longest frozen run is 48 frames (4.8 s).
  - Tracks hold 1,267–10,087 distinct values each; zlib ratios are 1.10–1.41; no duplicate hashes.
- **Raw JSONL of match 1925299:**
  - Every frame lists either exactly 22 players or none.
  - Extrapolated stretches have 40.4% zero second differences, against 32.3% for detected ones, so they are not synthetic linear fills.
  - x flips sign at half-time, as teams switch ends.
  - Track count (32) matches the lineup players with playing time.
- **Homogeneity:** all 20 matches belong to competition edition 870 (A-League 2024/25).
- **Rights:** I read the pinned LICENSE and the upstream README at the commit. `gh api` reports the repository as MIT and public; Hugging Face reports MIT for SkillCorner's bodypose data.
- **Novelty:**
  - `novelty.py --terms` matches nothing for SkillCorner; football/soccer terms find only DFL tracking (f32) and StatsBomb events (f32).
  - `--type trajectory_positions` lists no 16-bit family, and no recipe shares the instrument line or the archive.
  - `--list-width 16` shows no sports tracking, locally or downstream.
- **Conversion precedent:** exact decimal-lattice to scaled-integer conversion is accepted practice (`cod_iucrdata_shelx_hkl_intensity_centi_i32`, `marine_ie_intgn_tide_gauge_water_level_mm_i16`).
