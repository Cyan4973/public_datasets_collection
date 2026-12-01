# Slippi Melee raw GameCube stick X int8 development

## Outcome

I accepted `hf_slippi_melee_gcc_raw_stick_x_i8`. It is the first game-controller analog-input family in the corpus. Each sample is the native signed 8-bit raw main-stick X code of one human player's GameCube controller, read by Super Smash Bros. Melee NTSC 1.02 and recorded by Project Slippi every game frame (60 fps), for one tournament game.

Nothing comparable exists locally or downstream at any width:
- The nearest vocabulary entries are `ui_pointer_trace` (mouse coordinates, f32) and robot teleop joint state.
- The only earlier controller-stick idea, `tasvideos_n64_tas_analog_stick_i8`, was blocked on access policy and never built.
- Measured breadth (zlsim) is OK; the nearest family is `digitraffic_rata_train_gps_speed_u8` at distance 0.09.

## Source and rights

- Source: the Hugging Face dataset `erickfm/slippi-public-dataset-v3.7`, pinned at revision `c82be5f6e43f3388555cfe0cf8652580601f396d`. It mirrors altf4's Slippi Public SLP Dataset v3 (2020-10-26), with contributions from nikki and yashichi.
- Selection:
  - The revision holds 221,943 `.slp` files, which de-duplicate by LFS SHA-256 to 94,482 unique games.
  - Dropping files under 200,000 bytes leaves 94,380.
  - Sorting by LFS SHA-256 and taking 1,200 at even intervals gives the pick.
  - That order comes from the content hash, so the character mix follows the population.
- Download: 1,200 files, 2,814,421,058 bytes. Each file's size, SHA-256 and UBJSON magic are pinned in `sources.tsv`.
- License: CC0 1.0.
  - The pinned dataset card (sha256 `70d989a4f9cdf447f0a12d9e11436dfaa1cade562dd9103a07e4756d86252368`) declares `license: cc0-1.0`.
  - It quotes the compiler's release post: "CC0 Licensed, so use it however you want".
  - Its License section reads "CC0 1.0 — Public domain. Use however you want."
- Caveat: the CC0 dedication comes from the compiler of the collection, not from each tournament organiser. The content is machine-recorded game-state and controller-input logs, with no Nintendo assets.
- Privacy: downloads are stored as `<sha256>.slp` and samples are named `g<ordinal>_<sha12>_p<port>.i8`. Upstream repo paths in `sources.tsv` carry only public crew tags or event names. Samples and the index carry no tags, codes or dates.

## Shape and conversion

- Decoder: a pure-stdlib walker of the Slippi raw event stream.
  - The header is UBJSON `{U\x03raw[$U#l` plus a big-endian u32 length.
  - Events are stepped using each replay's own 0x35 payload-size table, so unknown commands are skipped by size.
- From each Pre-Frame Update (0x37) the walker reads the frame (i32 BE), the port, the follower flag and the **raw X s8 at payload offset 0x3A (spec 0x3B)**, copied unchanged.
- Policy:
  - Human ports only (Game Start player type 0).
  - Ice Climbers Nana follower events are skipped.
  - When a (frame, port) repeats in netplay rollback, the last event wins (84,756 duplicates, only in the 15 Slippi 3.7.0 replays).
  - Frames must be contiguous.
  - All frames from -123, including the pre-GO countdown, to game end are kept.
- Port rejects:
  - 50 digital box/keyboard controllers (fewer than 64 distinct codes; observed 3-19 fixed levels such as 0/±80/±90).
  - 2 non-human ports, 2 ports with frame gaps, and 1 constant port.
  - The idle guard (top-value share above 0.60) removes no analog port.
- Raw Y (only present in spec 3.15 and later), the processed float stick, the C-stick, the triggers and post-frame state are not emitted.

## Accepted output

- Replays decoded: 1,200 of 1,200.
  - Slippi versions: 1.7.1: 94, 2.0.1: 999, 2.2.0: 11, 3.0.0: 11, 3.3.0: 13, 3.7.0: 15, 3.9.0: 57.
- Games with samples: 1,198.
  - 1,153 games give two samples, 43 give one, one gives 3, one gives 4, and 2 give none.
- Primary series `gcc_raw_stick_x_i8`: 2,356 samples, 22,967,508 int8 values, 22,967,508 bytes.
- Sample length: minimum 1,911, median 9,660, maximum 22,165 values.
- Top-value share (neutral code): median 0.18, maximum 0.551.
- Aggregate SHA-256 of the sample bytes, in sorted sample-path order: `f0b5fc3d726a8aa72147ed0578ed8337467d8817d3806cd8073b05de5ba9ba0f`.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passes with no warnings.
- **Reproducibility:**
  - I ran `verify.sh` myself and it printed VERIFY OK: an independent walker re-derived every sample byte-for-byte, checked index fields, stored-int8 min/max and floors, and matched manifest totals.
  - `build.sh` reads only local `.data` files.
  - No credentials appear in any script.
- **Field identity:** I parsed 5 replays with my own `struct` code and compared spec 0x3B (s8) against the processed joystick float at spec 0x19.
  - The sign agrees in every case.
  - Melee's deadzone shows exactly: |raw| ≤ 22 always maps to 0.0, and 23 maps to 0.2875 = 23/80.
  - Large values map to about ±0.96-1.0 after circular clamping.
- **Distributions:**
  - Distinct codes per sample: 106-253 (median 205).
  - Order-0 entropy: median 5.7 bits; zlib ratio: median 0.50.
  - Modes sit at the neutral codes 0/±1. No fill warnings.
  - Per-version medians are nearly identical (extremes plateau near ±100, about 205 distinct codes), so console and netplay recordings form one regime.
- **High-gain sticks:** 14 samples (0.6%, all from 2.0.1 console replays) reach ±126..128. They ramp smoothly (0, −5, −37, −64, −86, −112, −126), so they are high-gain analog sticks on the same lattice, not a separate regime.
- **Digital split:** I re-walked every human port. The distinct-code histogram is cleanly bimodal: 51 ports below 20 codes (50 digital, 1 constant), then a gap up to 106 and 100-250+ for all kept ports.
- **Duplicates:** a 600-value window starting at frame 1000 matched in no two samples, so there are no near-duplicates from twin recordings.
- **Novelty:** I ran `novelty.py --url/--terms`, `--vocabulary` and `--type/--instrument/--archive`. None found a game-controller or human-stick family locally or downstream.
- **Volume:** 2,356 natural samples out of a population of 94k games. The 0.8% extraction ratio is tolerable because 23 MB of signal is kept, the events interleave so no range subset is possible, and no leaner source exists.
- **Minor note:** the manifest's "roughly -110..+110" range wording covers 99.2% of values; the observed extremes reach -128..127 in a few high-gain controllers.
