# SkillCorner A-League Broadcast Tracking: Player Pitch-X, Int16 Centimetres

Broadcast tracking data by [SkillCorner](https://skillcorner.com), from the
SkillCorner Open Data repository (released with PySport), MIT License.
Credit SkillCorner when using this material.

SkillCorner tracks players with computer vision on the broadcast video of
20 Australian A-League 2024/25 matches, at 10 frames per second. Positions are
metres from the centre spot, published with two decimals. This recipe emits
the pitch-length coordinate `x` of each player as exact signed centimetres
(`round(x*100)`, int16), one sample per (match, player) holding every frame in
which that player appears, period 1 then period 2.

```bash
bash staging/skillcorner_aleague_broadcast_tracking_player_x_cm_i16/download.sh   # ~1.82 GB
bash staging/skillcorner_aleague_broadcast_tracking_player_x_cm_i16/build.sh
bash staging/skillcorner_aleague_broadcast_tracking_player_x_cm_i16/verify.sh
```

## Source and pinning

- Repository `SkillCorner/opendata`, commit
  `4340d274572876239c154c90bc507a9b3250a656` (2026-09-14).
  `data/matches.json` lists 20 matches; the upstream README text still says 10.
- `data/matches/<id>/<id>_tracking_extrapolated.jsonl` are git-LFS objects
  (85-102 MB each, 1,823,448,331 bytes in total), fetched from
  `media.githubusercontent.com` at the pinned commit. `sources.tsv` pins each
  object's LFS sha256 oid and size, plus the size and sha256 of each
  `<id>_match.json`.
- License: the repository root `LICENSE` is MIT, "Copyright (c) 2020
  SkillCorner". The data files are committed to the same repository; there is
  no separate data license. The README asks users to credit SkillCorner.

## What is kept

- Series `player_x_cm_i16` (primary): `player_data[].x` for lineup players in
  frames whose `period` is 1 or 2. Null-x entries are skipped. Tracks with
  fewer than 1,000 values (late substitutes) are dropped, not concatenated.
- Left out: `y` (the symmetric short-axis sibling of x), the ball, possession,
  the camera-footprint polygon, and the `is_detected` flag. The index records
  each track's detected count and fraction, the period-1/period-2 split and
  boundary index, first and last frame, within-period frame gaps, and pitch
  size (104-106 m by 68 m).
- No player ids belong to the ball or a referee. `verify.sh` checks every id
  against the lineup in `match.json`; the ball object id (55) is excluded and
  every match lists no referees.

## Extrapolated positions

A large share of positions are SkillCorner's own extrapolations for players
who are off camera (`is_detected=false`): over the realized output 43.2% of
values are extrapolated and 56.8% detected (an early probe window near
kickoff showed about 83% extrapolated; the per-track fraction is in the index
and the overall one in `build_stats.json`). The extrapolated stretches are
smoother than optical in-stadium tracking. These positions are part of SkillCorner's published
"tracking_extrapolated" product, not a local imputation; this recipe does no
smoothing, interpolation or resampling.

## Personal data

The tracked people are professional footballers in broadcast public matches.
`match.json` (which contains names and birthdays) is read only for lineup ids
and pitch size. Samples and index carry only SkillCorner's opaque numeric ids.
