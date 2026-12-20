# ESTA CS:GO LAN Per-Player Health Timelines (uint8)

Collects the server-side **health points** (`hp`, integer 0..100) of every
player at every parsed game frame of professional Counter-Strike: Global
Offensive LAN matches, from the **LAN subset** of ESTA (Esports Trajectories &
Actions, Xenopoulos & Silva 2022, CC BY-SA 4.0).

- Source: <https://github.com/pnxenopoulos/esta>, pinned at commit
  `0e81f74d480689a83f6e1e90835c1eb6f7aa0de2`, directory `data/lan/`:
  680 awpy-parsed GOTV demos (`<uuid>.json.xz`, 0.37-6.7 MB compressed,
  25-75 MB JSON each), top LAN tournaments, July 2021 to May 2022.
- One series, `player_hp_u8`. One sample = one player's hp over every frame
  of every round of one match map, in frame order (about 2 frames per in-game
  second; parseRate 64 on ~128-tick demos). About 10 samples per demo.

```bash
staging/github_esta_csgo_lan_player_health_timeline_u8/download.sh   # ~1.79 GB
staging/github_esta_csgo_lan_player_health_timeline_u8/build.sh
staging/github_esta_csgo_lan_player_health_timeline_u8/verify.sh
```

## License and attribution

The repository `LICENSE` (it holds `data/`) is the CC BY-SA 4.0 legal code;
the README badge links to the CC BY-SA 4.0 deed. Cite:

> Peter Xenopoulos and Claudio Silva. *ESTA: An Esports Trajectory and Action
> Dataset.* arXiv:2209.09861, 2022.

Derived samples inherit CC BY-SA 4.0. The demos are public HLTV-listed
professional tournament recordings (the README says they are not private
demos). steamIDs and player names are used only transiently as the grouping
key. Only hp values are written.

## Download and integrity

`lan_files.tsv` lists the 680 files with size and git blob SHA-1, taken from
the git tree of the pinned commit (see `discover.sh`: depth-1 blobless clone
for the tree, then one HEAD per file for sizes). `download.sh`:

- pins `lan_files.tsv` itself, LICENSE and README by SHA-256, and checks the
  license header and the "680 demos" LAN description;
- fetches each file resumably (`curl -C - --retry 10 --speed-limit 1024
  --speed-time 120`, no `--max-time`) into `.part` and checks its size;
- validates each file: git blob SHA-1, xz magic, full xz decode (stream CRC),
  and a JSON object containing `"gameRounds"`. A bad file is deleted so a
  re-run fetches it again. Per-file stamps make re-runs cheap. A local
  `SHA256SUMS` is written, and build/verify re-check it.

Total download: 1,793,468,716 bytes of demos + 49 KB metadata. The kept
signal is ~34 MB (1 byte per player-frame). The ratio is poor but the
absolute kept size is meaningful, and no leaner source exists: hp lives
only inside the per-demo JSON.

## Extraction policy (build and verify agree)

- Demos are taken in sorted file-name order. Every `gameRounds` entry is
  walked except `isWarmup == true` (none observed), then every frame, side
  `t` then `ct`, every `players` entry.
- Players are keyed by **steamID**, never by side or slot, because teams swap
  sides at halftime. Entries without a positive integer steamID are skipped
  (none observed).
- Dead players stay listed in frames with `hp = 0` (`isAlive = false`). These
  zeros are source values and are kept. Frames where a player is absent
  (brief disconnects: a few frames with 4 players on a side) add nothing for
  that player, with no imputation.
- `hp` must be a JSON integer in 0..100, else the build fails. A steamID
  repeated within one frame is also fatal.
- A timeline is kept iff it has at least 1,000 frames, at least 50% of the
  longest timeline in the same demo (drops substitutes and short presences),
  and at least 2 distinct values. Kept timelines are numbered `p00..` by
  first appearance.
- Not emitted: armor, money, ping (constant on LAN), position, or any ID.

`verify.sh` re-derives every timeline from the downloads with separate code
(`scripts/verify_hp.py`). It checks:

- byte equality with the samples, and the index fields, sha256, min and max;
- no constant samples, nothing outside 0..100, no single value filling 80% or
  more, at least 50 distinct values;
- the floor, and the manifest and ingest-stats totals.

## Realized output (full build, 680 demos)

- 6,760 samples, 34,397,601 values = 34,397,601 bytes. 18,118 rounds and
  3,443,420 frames were walked, and 6,801 player timelines were seen.
- 676 demos give exactly 10 timelines each. 4 demos give none:
  `8578b2ae…`, `a218ab78…`, `d02d87ab…` and `f89a4a8d…` are partial
  recordings (4 to 6 rounds, at most 996 frames per player), so the
  1,000-frame floor drops all their players (40 drops). In one more demo an
  11th, short-presence player is dropped (41 drops in total).
- Timeline length: min 1,232 (one partial demo, `dffef490…`, kept because it
  clears the floor), median 5,008, max 12,662 frames (overtime).
- Fill: hp=100 60.2%, hp=0 23.9%, all 101 values 0..100 present.
- Maps (demos): de_mirage 130, de_inferno 124, de_nuke 116, de_ancient 83,
  de_vertigo 77, de_dust2 75, de_overpass 75. parseRate 64 in every demo.

The material is a structured staircase: a reset to 100 each round, damage
steps down, and a hold at 0 after death. It is low-entropy (about 2 bits/value
order-0) but new to the corpus: there is no esports or game-state telemetry
at any width.
