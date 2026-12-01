# Slippi Public Dataset v3.7: Raw GameCube Controller Stick X (int8)

Native signed 8-bit **raw main-stick X readings of human GameCube
controllers**, one value per game frame (60 fps), from Super Smash Bros. Melee
tournament replays recorded by [Project Slippi](https://slippi.gg/). One
sample = one human player's stick-X stream for one game.

## Source and license

- Hugging Face mirror `erickfm/slippi-public-dataset-v3.7`, pinned at revision
  `c82be5f6e43f3388555cfe0cf8652580601f396d`.
- The dataset card (pinned by SHA-256 and re-checked by `download.sh`) declares
  `license: cc0-1.0` and quotes the compiler's release post:

  > Public SLP Dataset v3 is ready!
  > - 95,102 SLP files.
  > - Unzips to 200GB.
  > - All tournament sets, with varying skill levels.
  > - Pruned to remove handwarmers, doubles, <30 second matches.
  > - CC0 Licensed, so use it however you want
  >
  > — altf4, Slippi Discord (10/26/2020)

  and states: "Originally compiled and shared by **altf4** on the Slippi
  Discord (October 2020), with contributions from nikki and yashichi.
  Mirrored here for convenient programmatic access." Its License section
  reads "CC0 1.0 — Public domain. Use however you want."
- Caveat: the CC0 dedication comes from the collection's compiler, not from
  each tournament organiser. The replays are game-state and controller-input
  logs; they contain no Nintendo assets.

## Selection

`discover.sh` lists the whole revision through the paged tree API (221,943
`.slp` files; each game sits in every character directory it involves, so
there are 94,482 unique LFS objects). `scripts/select_replays.py` de-duplicates
by LFS SHA-256, drops files below 200,000 bytes (102), sorts by LFS SHA-256
and takes 1,200 at even intervals. That order comes from the content hash and
is independent of character, event or player, so the pick is an unbiased
spread whose character mix follows the population (Fox, Marth, Falco, Falcon
and Sheik dominate, plus 19 other characters). The download is 2,814,421,058
bytes. `sources.tsv` pins path, size and SHA-256. Repo paths carry player
tags; local files are stored as `<sha256>.slp`, and samples are named
`g<ordinal>_<sha256 prefix>_p<port>.i8`. No tags, codes, dates or metadata
reach the samples or the index.

## Decode

Pure stdlib (`scripts/slp_raw_stick.py`). The file starts with the UBJSON
header `{U\x03raw[$U#l` and a big-endian u32 raw length. The raw stream starts
with the 0x35 event-payload size table, and every event is skipped or read by
its table size, including unknown ones (0x10 message splitter, 0x3D gecko
list, ...). The walker reads:

- 0x36 Game Start: version, and player type per port at payload `0x65+0x24*i`
  (0 = human).
- 0x37 Pre-Frame Update: frame (i32 BE), port, follower flag, and **raw X at
  payload offset 0x3A** (spec 0x3B, s8). Replays whose pre-frame payload is
  shorter than 0x3B (Slippi < 1.2.0) are rejected.

Policy:

- Nana follower events are skipped.
- If a (frame, port) repeats (netplay rollback), the last event wins.
- Frames must be contiguous.
- All frames from -123 (the pre-GO countdown, stick live) to game end are kept.
- Human ports only.
- Analog controllers only: a port whose stream has fewer than 64 distinct
  codes is dropped as a digital (box/keyboard-style) controller. On the 1,200
  replays the distinct-code count is cleanly bimodal: 50 human ports have 3-19
  distinct codes (fixed levels such as 0/+-80, +-90), every other port has
  100-250+. These are a different signal regime, so they are excluded rather
  than mixed in.
- A port is also dropped if it has fewer than 1,000 frames, is constant, has
  one value covering more than 60% of its frames (idle/AFK guard), or
  duplicates another stream. The 60% cap is deliberately loose. The share of
  the top (neutral) code over analog ports is a continuous distribution up to
  0.55, driven by how much a player rests at neutral, and a tighter cap (an
  earlier draft used 35%) would cut 70 real analog players off that tail. On
  this pick the cap removes no analog port; only the constant port fails it.

Probe on two full replays (Slippi 2.0.1, about 9.8k and 10.3k frames per
port): ranges -111..107, top-value shares 0.12-0.18.

Only raw X is emitted. The processed float stick, C-stick, triggers and
buttons are excluded, as are raw Y (only in spec >= 3.15) and post-frame
state. Ports are never concatenated.

## Scripts

- `download.sh`: resumable curl for the card and 1,200 replays. Checks size,
  SHA-256 and the UBJSON header.
- `build.sh`: synthetic self-test of the walker (two ports, Nana follower,
  rollback duplicate, message-splitter and gecko events, raw-length-0 replay,
  short pre-frame, unknown command), then the build. Rejects by reason go to
  `filtered/<id>/build_summary.json`.
- `verify.sh`: an independent walker re-derives every sample and checks bytes,
  index fields, stored-int8 min/max, top-value share, floors and manifest
  totals.

## Expected scope

Realized: 2,356 samples (2 per game in 1,153 games, 1 in 43, 3-4 in 2,
none in 2) totalling 22,967,508 int8 values; per-sample 1,911..22,165 values,
median 9,660. All 1,200 replays decode (Slippi 1.7.1: 94, 2.0.1: 999, 2.2.0:
11, 3.0.0: 11, 3.3.0: 13, 3.7.0: 15, 3.9.0: 57). Port rejects: 50 digital
controllers, 2 non-human ports, 2 ports with frame gaps, 1 constant port.
Rollback duplicates (84,756 events, last wins) occur only in the 15
Slippi 3.7.0 netplay replays. Top-value share of the kept samples:
median 0.18, max 0.55.
