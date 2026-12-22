# Slippi Public Dataset v3.7: Per-Frame Character Damage Percent (float32)

Native IEEE float32 **damage percent** of each human player's character, one
value per game frame (60 fps), from Super Smash Bros. Melee tournament
replays recorded by [Project Slippi](https://slippi.gg/). One sample = one
human player's percent stream for one game.

This is game-engine state, not controller input. Percent is a
piecewise-constant float32. It is 0.0 at game start and after every stock
loss, holds steady between hits, and jumps on each hit by the move's damage
times the stale-move multiplier. That multiplier makes most accumulated
values non-integer (4.5523, 17.82, 121.77, ...).

## Relation to the accepted stick-X recipe (disjoint replays)

`hf_slippi_melee_gcc_raw_stick_x_i8` already uses this archive: it holds int8
raw controller stick X from pre-frame events (0x37) of 1,200 replays. This
recipe differs from it in four ways:

- **different replay files**: none of the 1,199 replays here is one of the
  1,200 stick-X replays. `excluded_stick_x_sources.tsv` is a verbatim copy of
  the accepted recipe's `sources.tsv`. `scripts/select_replays.py` first
  recomputes the stick-X picks and asserts that they reproduce that file
  exactly. It then takes the midpoints between consecutive stick-X picks in
  the same content-hash order. `download.sh` (before any fetch) and
  `verify.sh` both re-assert zero SHA-256 overlap. So no file contributes to
  both recipes: this is not a column slice of the same files.
- **different event and field**: post-frame update (0x38) percent, versus
  pre-frame (0x37) raw stick.
- **different quantity**: engine-computed damage state, versus human analog
  input.
- **different width**: float32, versus int8.

## Source and license

- Hugging Face mirror `erickfm/slippi-public-dataset-v3.7`, pinned at revision
  `c82be5f6e43f3388555cfe0cf8652580601f396d`.
- The dataset card is pinned by SHA-256 `70d989a4...` (re-checked by
  `download.sh`; re-fetched 2026-12-22, unchanged). It declares
  `license: cc0-1.0` and quotes the compiler's release post:

  > Public SLP Dataset v3 is ready! ... All tournament sets, with varying
  > skill levels. Pruned to remove handwarmers, doubles, <30 second matches.
  > CC0 Licensed, so use it however you want — altf4, Slippi Discord (10/26/2020)

  Its License section reads "CC0 1.0 — Public domain. Use however you want."
- Caveat: the CC0 dedication comes from the collection's compiler, not from
  each tournament organiser. The replays are game-state and controller-input
  logs and contain no Nintendo assets.

## Selection

`discover.sh` lists the pinned revision through the paged tree API (221,943
`.slp` files, 94,482 unique LFS objects, 94,380 of at least 200,000 bytes),
exactly as the stick-X recipe did. The stick-X picks are
`a_i = round(i*(n-1)/1199)` over the SHA-256-sorted list. This recipe takes
`(a_i + a_{i+1}) // 2` for i = 0..1198, which gives 1,199 replays and
2,839,178,162 bytes. That order comes from the content hash and is independent
of character, event and player, so the pick is again an unbiased spread over
the population. Character-directory memberships: FOX 677, FALCO 558, MARTH 493,
CPTFALCON 411, ZELDA_SHEIK 322, PEACH 81, JIGGLYPUFF 57, SAMUS 49,
GANONDORF 43, ICE_CLIMBERS 29, plus 14 others.

`sources.tsv` pins path, size and SHA-256. Local files are stored as
`<sha256>.slp`. Samples are named `<first 16 hex of SHA-256>_p<port>.f32`
(hash and port only). The UBJSON metadata element, which holds player tags,
is never read. No tags, codes, characters, stages or dates reach the samples
or the index.

## Decode

Pure stdlib (`scripts/slp_percent.py`). The walker is the same as the stick-X
recipe's:

- The file starts with `{U\x03raw[$U#l` and a big-endian u32 raw length.
- The raw stream starts with the 0x35 event-payload size table, and every
  event is skipped or read by its table size.

Read:

- 0x36 Game Start: version, and player type per port at payload `0x65+0x24*i`
  (0 human, 1 CPU, 3 empty).
- 0x38 Post-Frame Update: frame (i32 BE), port, follower flag, and **percent
  at payload 0x15..0x18** (spec offset 0x16 counting the command byte;
  float32 BE). The 4 bytes are byte-swapped to little-endian and copied
  bit-exactly. The verifier instead decodes `>f` and re-encodes `<f`
  independently.

Policy:

- Human ports only (CPU, demo and empty ports dropped).
- Ice Climbers: Nana follower events (byte 5 != 0) are skipped, so each
  Ice Climbers port keeps exactly one stream (Popo's).
- Netplay rollback re-sends of a (frame, port) keep the last event, and frames
  must be contiguous.
- All recorded frames from -123 (pre-GO countdown, percent 0.0) to game end
  are kept. Plateaus are **not** de-duplicated, and there is **no fill cap**.
- A port is dropped only when it has fewer than 1,000 frames, is constant
  (never hit), has a value that is non-finite or outside 0..999 (never seen in
  the probe), or duplicates another stream.

Only percent is emitted. Position, facing, shield, the action-state frame
counter, stocks and all pre-frame fields are excluded. The frame counter is a
different process and would be a separate candidate if it is wanted at all.

## Guards and probe evidence

The probe used 7 full replays from `sources.tsv` (5 even-spaced, 2 Ice Climbers),
giving 14 player-games. They covered Slippi 2.0.1 and 1.7.1, and one game
with 13,959 Nana events skipped.

- **Range**: 0.0 to 190.9; never negative.
- **Fill**: the top value (usually 0.0) covers 0.08 to 0.38 of a sample
  (median 0.17). No sample is at or above 0.8.
- **f16-recoverability** follows the openipf_powerlifting_attempt_kg_f32
  precedent (0.90 guard). The per-sample binary16 round-trip fraction is
  0.08 to 0.70 (median 0.29; 0.33 over all values). It equals the
  integer-valued share almost exactly: integer plateaus (0, 17, 40, ...)
  round-trip, while stale-move plateaus (4.5523, 121.77, ...) do not.
  `verify.sh` fails if the median per-sample fraction exceeds 0.90.
- **Entropy / plateaus**: 11 to 228 runs per sample (median 50), and 11 to 224
  distinct values. This is very compressible material: the preview best
  ratio was about 144×.
- **Preview Strict v2** (`zlsim.py gate` on the 14 probe samples): verdict
  STRONG. The nearest family is coco_panoptic_segment_id_u32 at fdist 0.52,
  the production gap is -26%, and there are no fill warnings. The full build
  must re-check this.

Every index row carries `top_value_share`, `f16_recoverable_fraction`,
`integer_fraction`, `runs` and `distinct_values`.
`filtered/<id>/build_summary.json` summarizes them, together with the
rejects by reason and the Slippi version histogram.

## Scripts

- `discover.sh`, `scripts/select_replays.py`: metadata-only listing and the
  reproducible disjoint selection.
- `download.sh`: resumable, stall-bounded curl for the card and 1,199
  replays. It checks disjointness first, then size, SHA-256 and the UBJSON
  header of every file.
- `build.sh`: synthetic self-test of the walker, then the build. The
  self-test covers two human ports plus a CPU port, a Nana follower with
  junk percent, a rollback duplicate with a stale value, a decoy float at the
  same offset in the pre-frame event, message-splitter and gecko events, an
  unfinalized replay, a short post-frame payload and an unknown command.
- `verify.sh` (`scripts/verify_slp.py`): independent walker. It re-derives
  every sample and checks the bytes, every index field (stored-float32
  min/max and the statistics), floors, disjointness, the f16 guard and the
  manifest totals.

## Realized scope (build 2026-12-22)

- 1,198 of the 1,199 replays produce samples. One replay is rejected whole
  because its event stream has an unknown command (0x16).
- That gives **2,402 samples, 23,513,503 float32 values and 94,054,012 bytes**.
  Most replays (1,191) have 2 human ports. A few have 4 (3 replays), 3 (2) or
  1 (2), because a handful of doubles or CPU games survived the compiler's
  pruning.
- Values per sample: 1,827 to 28,924, median 9,607.
- 4 ports were dropped: 1 CPU/non-human, 2 with frame gaps after rollback
  de-duplication, and 1 constant.
- 259,288 Nana follower events and 48,848 rollback re-sends were skipped.
- Versions: 2.0.1 (983 replays), 1.7.1 (79), 3.9.0 (72), 3.3.0 (26),
  2.2.0 (16), 3.7.0 (13), 3.0.0 (9).
- Range: 0.0 to 287.25. Nothing is negative and nothing is above 999.
- **Fill**: the per-sample top-value share has median 0.164 (p10 0.107,
  p90 0.273). Only 7 samples reach 0.8 or more, with a maximum of 0.974. Those
  are short or near-unhit games, e.g. a player who took only 3% before the
  opponent quit. They are kept as natural records. No data was dropped to
  improve the fill numbers.
- **f16-recoverability**: 0.295 over all values. Per sample, the median is
  0.279 (p10 0.147, p90 0.514). 22 samples exceed 0.9; these are games whose
  percent only took integer steps. The integer share over all values is 0.280.
- Runs per sample: 2 to 228, median 52. Distinct values per sample: 2 to 224,
  median 48.
- **Strict v2** (`zlsim.py gate`, full build): verdict **STRONG**, no sibling
  clones, no fill or interleave warnings.
  - Nearest family: coco_panoptic_segment_id_u32, fdist 0.554, d_bf 0.75.
  - Own best ratio 142× (zl.zstd); the production gap is -24.7%.
