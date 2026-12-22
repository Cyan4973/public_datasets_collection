# Slippi Melee post-frame damage percent float32 development

## Outcome

I accepted `hf_slippi_melee_post_frame_damage_percent_f32`. Each sample is the native IEEE float32 damage percent of one human player's character, held by the Super Smash Bros. Melee NTSC 1.02 engine and recorded by Project Slippi in the post-frame update of every game frame (60 fps), for one tournament game.

The series is piecewise-constant:
- It is 0.0 during the countdown and after every respawn.
- It holds steady between hits.
- On each hit it steps up by the move's damage times the stale-move multiplier, so most accumulated values are non-integer (37.3304, 80.8504, ...).

Novelty:
- The archive is already used by `hf_slippi_melee_gcc_raw_stick_x_i8` (int8 controller stick X from pre-frame events). This recipe reads a different event (0x38 rather than 0x37), a different quantity (engine damage state rather than human analog input) and a different width, from a disjoint set of 1,199 replay files.
- The only other player-health family is `github_esta_csgo_lan_player_health_timeline_u8` (CS:GO, u8, 2 Hz). This recipe is the first such family at 32 bits, so the label is `new_content_same_modality`.
- Strict v2 measured STRONG: nearest family `coco_panoptic_segment_id_u32` at fdist 0.554 and d_bf 0.75, production gap -24.7%. There were no redundant-series, sibling-clone, fill or interleave warnings.

## Source and rights

- **Source:** the Hugging Face dataset `erickfm/slippi-public-dataset-v3.7`, pinned at revision `c82be5f6e43f3388555cfe0cf8652580601f396d`. It mirrors altf4's Slippi Public SLP Dataset v3 (2020-10-26).
- **Selection:**
  - The universe is the same as the stick-X recipe's: unique LFS objects of at least 200,000 bytes, sorted by LFS SHA-256, n = 94,380.
  - `scripts/select_replays.py` recomputes the stick-X picks `a_i = round(i*(n-1)/1199)` and asserts they reproduce `excluded_stick_x_sources.tsv`, which is identical to the accepted recipe's `sources.tsv`.
  - It then takes the midpoints `(a_i + a_{i+1}) // 2`: 1,199 replays, 2,839,178,162 bytes.
  - `download.sh` and `verify.sh` both assert zero SHA-256 overlap with the stick-X set.
  - Each file's size, SHA-256 and UBJSON magic are pinned in `sources.tsv`.
- **License: CC0 1.0.**
  - The pinned dataset card (sha256 `70d989a4f9cdf447f0a12d9e11436dfaa1cade562dd9103a07e4756d86252368`, re-checked by `download.sh`) declares `license: cc0-1.0`.
  - It quotes the compiler's release: "CC0 Licensed, so use it however you want".
  - Its License section reads "CC0 1.0 — Public domain".
  - Caveat: the dedication comes from the collection's compiler, not from each tournament organiser. The content is machine-recorded game state with no Nintendo assets.
- **Privacy:** downloads are stored as `<sha256>.slp` and samples are named `<sha16>_p<port>.f32`. The UBJSON metadata, which holds player tags, is never read. Samples and the index carry no tags, codes, characters or dates.

## Shape and conversion

- **Decoder:** a pure-stdlib Slippi walker.
  - The header is UBJSON `{U\x03raw[$U#l` plus a big-endian u32 raw length.
  - Events are stepped using each replay's own 0x35 payload-size table.
- **Fields read:**
  - Game Start (0x36): version, and player type at payload `0x65+0x24*i`.
  - Post-Frame Update (0x38): frame (i32 BE), port, follower flag, and **percent at payload 0x15..0x18** (spec 0x16). Percent is a big-endian float32, byte-swapped to little-endian with no other change.
- **Policy:**
  - Human ports only.
  - Ice Climbers Nana follower events are skipped (259,288).
  - When a (frame, port) is re-sent by netplay rollback, the last copy wins (48,848 re-sends).
  - Frames must be contiguous.
  - All frames from -123 to game end are kept.
  - Plateaus are not de-duplicated and there is no fill cap.
- **Rejects:**
  - 1 replay rejected whole (unknown command 0x16).
  - Ports: 1 non-human, 2 with frame gaps, 1 constant.
- Only percent is emitted. Position, shield, action state, stocks and pre-frame fields are excluded.

## Accepted output

- Replays with samples: 1,198 of 1,199.
  - Ports per replay: 2 ports in 1,191 replays, 4 in 3, 3 in 2, 1 in 2.
  - Slippi versions: 1.7.1: 79, 2.0.1: 983, 2.2.0: 16, 3.0.0: 9, 3.3.0: 26, 3.7.0: 13, 3.9.0: 72.
- Primary series `damage_percent_f32`: **2,402 samples, 23,513,503 float32 values, 94,054,012 bytes**.
- Sample length: minimum 1,827, p10 6,372, median 9,607, p90 13,384, maximum 28,924 values.
- Range: 0.0 to 287.25. Per-sample maximum: median 136.1, p90 170.2.
- Top-value share: median 0.164 (p10 0.107, p90 0.273). 7 samples are at or above 0.8, with a maximum of 0.974; these are idle or barely-hit games, kept as natural records.
- Binary16-recoverable fraction: 0.295 overall, per-sample median 0.279. Integer fraction overall: 0.280.
- Runs per sample: median 52, p90 79, maximum 228.
- Aggregate SHA-256 of the sample bytes, in sorted sample-path order: `e72ab52452fdcf43601531cb40183107dace41b3fbcb3a6f275adbe44c3aa760`.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passes with no warnings.
- **Reproducibility:** I re-ran `verify.sh` and it printed VERIFY OK. The independent walker re-derived all 2,402 samples byte for byte, along with every index field, the floors, the disjointness check, the f16 guard and the manifest totals. `build.sh` and `verify.sh` do no network I/O.
- **Bytes:** inspected with stdlib `struct`.
  - Exponents are 0 and 127-134 (no NaN or denormal).
  - Stale-move fractions such as 1.82, 2.73, 0.91 and 11.83 appear as step sizes.
  - Every down-step goes to exactly 0.0 (602 of 602 in a 1/10 subsample), with 0-3 resets per sample.
  - No two samples share the same run-value sequence.
- **Semantics:** my own raw walker on 8 ports from 4 replays matched the sample bytes.
  - Every percent reset occurs exactly 60 frames (the respawn) after a stock decrement at post-frame 0x21.
  - Shield (0x1A) peaks at 60.0, which confirms the percent offset.
- **Rights:** the local card has sha256 `70d989a4…`, and a fresh scratch fetch of the pinned README gives the identical hash. The card says cc0-1.0 and contains the CC0 dedication quote. No credentials appear in any script.
- **Novelty:** `novelty.py` crashed on an unrelated staging draft's malformed URL (`exomol_trans_einstein_a_f32`), so I ran it through a tolerant wrapper in /tmp.
  - The only hits are the accepted stick-X recipe from the same archive (disjoint files, different field) and its downstream mirror `gcc_raw_stick_x_i8`.
  - `--type esports_player_health_state` returns only the CS:GO u8 health family.
- **Caveat:** this is very low-entropy step material (Strict v2 best ratio 142×). It is accepted because it is native engine state at natural record boundaries, and the -24.7% production gap shows the current model handles it poorly.
