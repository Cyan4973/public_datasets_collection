# SC2EGSet StarCraft II: per-player camera viewport target X (uint16)

One uint16 stream per **active player per professional 1v1 StarCraft II
tournament replay**. Each value is the horizontal map coordinate that the
player's camera is centred on at a `CameraUpdate` game event (edge or keyboard
scrolling, minimap click, camera-location hotkey, base cycling). It is stored in
the native SC2 replay-protocol unit of **1/256 map cell**. Events stay in
game-loop order.

- Source: SC2EGSet (Białecki et al., *Scientific Data* 10, 600, 2023,
  doi:10.1038/s41597-023-02510-7). The official Hugging Face mirror
  `Kaszanas/SC2EGSet` is pinned at revision
  `263db0964102b1dc820589132629686e1ab654a8` (v2.1.0). Every pack was
  re-processed with SC2InfoExtractorGo 2.1.3.
- Scope: the **45 tournament packs whose outer zip is ≤ 160,000,000 bytes**
  (`packs.tsv`, 4,110,671,841 bytes, resolved by `discover.sh`). They cover
  every year from 2016 to 2024: WCS, IEM, HomeStory Cup, TSL, WESG, ASUS ROG,
  StayAtHome Story Cup, ESL Masters, EWC and others. The 26 larger packs
  (165–668 MB, mostly DreamHack/ESL Masters) and the 9.5 GB merged zip are
  excluded. Only their size is a reason: the full 12.6 GB pack set would
  exceed the download budget.

## Licence

- The HF dataset card declares `license: cc-by-4.0`. The `License` file at the
  pinned revision is the full *Attribution 4.0 International* legal code
  (sha256-pinned and checked by `download.sh`). The CHANGELOG records
  "v1.0.1 (2023/06/05) Relicensed to CC-BY 4.0".
- The Scientific Data article says the dataset "is indexed on Zenodo and
  published under the CC BY 4.0 International conforming with the 'Blizzard
  StarCraft II AI and Machine Learning License'". It also says Blizzard
  representatives were contacted before the processed data was released.
- Upstream layer: the original `.SC2Replay` files are Blizzard game
  recordings. They are covered by the **Blizzard StarCraft II AI and Machine
  Learning License**. This recipe emits only one numeric field derived by the
  authors' extractor.
- Attribution (CC BY 4.0): Białecki A., Jakubowska N., Dobrowolski P.,
  Białecki P., Krupiński L., Szczap A., Białecki R., Gajewski J. *SC2EGSet:
  StarCraft II Esport Replay and Game-state Dataset.* Scientific Data 10, 600
  (2023).

## Privacy

The replay JSON contains professional players' public nicknames, toon handles
and clan tags. **None of these are emitted**, not even in the index. Each index
row carries only the pack name, the replay hash (the file name upstream), the
in-game player slot (`playerID`), the game version and the map width.

## Conversion

1. `download.sh` uses curl (`-C -`, stall-based abort, no `--max-time`) to
   fetch each pack and checks its size, its HF LFS sha256, that it contains
   `<pack>_data.zip` and `<pack>_summary.json`, and that the summary carries
   `Summary.gameVersions`. It then writes `SHA256SUMS`.
2. `build.sh` / `scripts/sc2cam.py`: for each pack, stream-extract the
   bzip2-compressed `<pack>_data.zip` to a temporary file. Then `json.loads`
   each `<hash>.SC2Replay.json` (sorted by name) one at a time.
   - Keep a replay only if `ToonPlayerDescMap` has exactly 2 players with
     distinct integer `userID`/`playerID`, `details.gameSpeed == "Faster"`, it
     has a positive integer `initData.gameDescription.mapSizeX`, and
     `gameEvents` is non-empty. Skip a replay hash already seen in an earlier
     pack.
   - From `gameEvents`, take `evtTypeName == "CameraUpdate"` events with a
     non-null `target` whose `userid.userId` is one of the two players'
     `userID`. This drops observers, casters and referees: tournament replays
     typically carry 3–6 extra user ids.
   - Compute `v = target.x * 256` and **assert** that it is an integer in
     `[0, min(65535, mapSizeX*256)]`. Any violation aborts the build, so a pack
     with a different scaling fails loudly.
   - **Game-level dedup.** The same game sometimes appears as several replay
     files with different hashes. Some are saved by different clients, so
     the player streams are byte-identical or differ by 1–2 trailing
     events. Others come from a crashed tournament game resumed from replay:
     the new recording replays the original up to the resume point, then
     continues. All valid replays are collected first. Replays whose two
     player streams both have ≥ 50 events are grouped by a fingerprint:
     game version, `mapSizeX`, and the first 50 camera values of each
     player in `playerID` order. In each group, only the replay with the most
     player camera events is kept (ties go to the earliest in pack/name
     order). Dropped replays are counted as `replay_duplicate_game` and
     logged with the replay that was kept. As a backstop, the build and
     verify both fail if any two emitted samples are byte-identical.
   - Drop a player stream if it has fewer than **100** events (walkovers,
     instant leaves) or only one distinct value. Drops are counted per pack in
     `filtered/<id>/ingest_stats.json`.
   - Write each stream as raw LE uint16 to
     `samples/<id>/camera_target_x_u16/<pack>__<hash>__p<playerID>.bin`.
3. `verify.sh` / `scripts/verify_sc2cam.py` re-extracts every pack and
   re-derives every stream with separate code (lattice check via
   `frexp`/`ldexp`). It compares bytes, every index field (including
   sha256/min/max computed from the stored u16), the ingest stats and the
   manifest totals. It enforces floors, no duplicate samples, ≥1000 distinct
   values overall, and a top-value share below 0.8.

### Scaling note (differs from the candidate card)

The card claimed `x*8192`, based on the authors' GitHub test replay. On real
pack data, `target.x` is in map cells at 1/256 resolution. For example, x =
115.25 on a 160-cell map and y = 18.5078125 = 18 + 130/256. `x*8192` would
overflow uint16. `x*256` is integral for 100% of player camera events in the
2016 (game 3.1.1) and 2024 (game 5.0.13) packs that were probed, and its
maximum equals the map's camera bound (e.g. 51,712 = 202×256 on a 224-cell
map). This matches the replay protocol's 16-bit fixed-point camera target.

## Homogeneity

There is one quantity: an active player's camera target X. The unit is 1/256
cell in every game version, and all games are competitive 1v1 tournament games
at "Faster" speed, processed by one extractor version. Map width changes the
span, not the unit or the semantics. The Y axis is a symmetric sibling and is
deliberately not emitted. The two players of a replay are separate natural
records of the same quantity, not channels.

Game versions differ in how often camera events are recorded. On the probed
packs, the 2016 games median is about 1,000 events per player and the 2024
games median is about 1,450.

## Realized output

Full build over all 45 packs (`ingest_stats.json` aggregate sha256
`7ad587b9…2591`):

- 8,378 replay JSONs were read and 8,246 used.
- 44 replays were skipped:
  - 11 were not 1v1 (not exactly 2 `ToonPlayerDescMap` players).
  - 2 had a malformed player map.
  - 31 had `mapSizeX = 0`. All 31 are in `2020_StayAtHome_Story_Cup_2`
    (game 4.12.0). The upstream extractor did not write a map size, so the
    value bound cannot be checked and the replays are skipped rather than
    trusted.
- Duplicates: no replay hash appeared twice, but **88 replays were removed
  as duplicate games**, in 87 fingerprint groups across 12 packs. Most of
  them are in 2017_WCS_Jonkoping (27), 2017_WCS_Austin (13),
  2017_WCS_Montreal (10, some duplicated across Austin/Montreal),
  2018_WCS_Austin (9), 2016_WCS_Winter (8) and IEM Katowice 2017 (6).
  - The first build had no game-level dedup. It emitted 142 byte-identical
    sample pairs (67 games with both streams identical, 8 with one stream identical and the other differing by 1–2 trailing events),
    and verify rejected it.
  - The 100-value prefix first chosen missed one crashed-and-resumed game
    (2021_Cheeseadelphia), where one player's stream diverged at value 99.
    The prefix was lowered to 50 to catch it.
  - With a 10-value prefix, only 2 further pairs would group. Both are
    distinct games that share their opening camera positions and diverge
    after 10–15 events. They are kept.
- Events: 24,776,227 player camera events were emitted. Of the 25,017,169
  read, the rest belong to duplicate-game replays or dropped streams.
  6,508,706 null-target CameraUpdates were skipped and 86,780,057
  observer/caster CameraUpdates were excluded.
- Streams: 42 were dropped for having fewer than 100 events (walkovers,
  instant leaves) and 1 was dropped as empty. The 16,449 kept samples come
  from 8,227 distinct games.
- **16,449 samples, 24,776,227 uint16 values, 49,552,454 bytes.**
  - Values per sample: min 107, median 1,279, max 17,074.
  - Values range from 3,840 to 51,712 (51,712 = 202×256 on 224-cell maps).
- Game-version mix by sample: 3.x 4,667, 4.x 5,563, 5.x 6,219. The most
  common map widths are 200, 168, 176, 184 and 192 cells.

Self-test on 2 probe packs (2016_IEM_10_Taipei, 2024_StaraZagora): 125
replays, 250 samples, 401,698 values, median 1,339.5, min 234, max 6,477, and
35,779 distinct values. No streams were dropped.
