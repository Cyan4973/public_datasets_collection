# ESTA CS:GO LAN per-player health timeline uint8 development

## Outcome

Accepted `github_esta_csgo_lan_player_health_timeline_u8`. It has one primary series, `player_hp_u8`: the server-side health points (integer 0..100) of each player at every parsed game frame of every round of one professional Counter-Strike: Global Offensive LAN match map. Values are stored unchanged as native uint8.

This is the corpus's first esports game-state telemetry. Nearby accepted game material is a different quantity:
- Slippi GameCube stick input (`hf_slippi_melee_gcc_raw_stick_x_i8`)
- CoinRun rendered frames
- BabyAI symbolic grids
- chess.com and StatsBomb match records

The series is a bounded staircase: a reset to 100 each round, damage steps down, and a hold at 0 after death.

## Source and rights

- Source: ESTA (Esports Trajectories & Actions), <https://github.com/pnxenopoulos/esta>, `data/lan/`, pinned at commit `0e81f74d480689a83f6e1e90835c1eb6f7aa0de2`.
- Files: 680 awpy 1.x parsed GOTV demos (`<uuid>.json.xz`), 1,793,468,716 bytes compressed. Each is pinned by size and git blob SHA-1 in `lan_files.tsv`, which is itself pinned by SHA-256 `7a32e556…`.
- Download checks: xz magic, a full xz decode, and a JSON object containing `gameRounds`.
- License: CC BY-SA 4.0. The repository `LICENSE` (SHA-256 `3dc53346…`) is the full legal code and covers the `data/` tree. The README badge links to the CC BY-SA 4.0 deed.
- Citation: Xenopoulos & Silva, *ESTA: An Esports Trajectory and Action Dataset*, arXiv:2209.09861.
- The README states the demos come from public HLTV-listed professional tournaments and are not private demos.
- steamIDs and names are used only as a transient grouping key. Only hp is written.

## Shape and conversion

- One natural sample is one player's hp over all frames of all rounds of one demo (one match map), in frame order. Players are keyed by steamID, so the halftime side swap does not split timelines.
- All 680 demos share identical parser parameters: parseRate 64, parseFrames and parseKillFrames false.
- All are GOTV recordings at tickRate 127 or 128.
- Frames sit on a uniform 64-tick (0.5 s) grid that starts at freeze-time end.
- Dead players remain listed with hp 0. Those zeros are kept as source values.
- A frame where a player is absent adds nothing to that player's timeline; nothing is imputed.
- Non-integer or out-of-range hp is fatal, and so is a steamID repeated within one frame.
- A timeline is kept if it has at least 1,000 frames, at least 50% of the longest timeline in its demo, and at least 2 distinct values.
- The Online subset (878 demos) is excluded. ESTA defines LAN and Online as separate subsets.

## Accepted output

- Demos walked: 680. Rounds: 18,118 (0 warmup or null-frame rounds). Frames: 3,443,420.
- Player timelines seen: 6,801. Dropped as short: 41.
  - 40 come from 4 partial IEM Fall 2021 recordings (8578b2ae, a218ab78, d02d87ab, f89a4a8d) of 4-6 rounds and 630-996 frames each.
  - 1 is an 11th short-presence player.
- Demos yielding exactly 10 timelines: 676.
- Primary samples: 6,760
- Primary values = bytes: 34,397,601
- Sample length: min 1,232, median 5,008, max 12,662
- Value shares: hp=100 60.2%, hp=0 23.9%; all 101 values present.
- Maps (demos): de_mirage 130, de_inferno 124, de_nuke 116, de_ancient 83, de_vertigo 77, de_dust2 75, de_overpass 75.
- Aggregate SHA-256 of sample SHA-256s: `674d90a38fa6ecce89ad4a0d508836cdea2bdaf7ae6485670d867c19097f8fc8`
- Strict v2: OK. Nearest is `local:movebank_bas_gls_light_level_u8:gls_light_level_10min_u8` (fdist 0.311, d_bf 0.12, c_top3 0.40). best_bf is 25.9 (`zl.delta_int`) and transformer gap_pct is -3.7%.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** `verify.sh` ran to completion, exit 0. The independent re-derivation matched all 6,760 samples byte for byte, along with sha256, min/max, index fields, ingest stats and manifest totals.
- **Build is local:** `build.sh` and `verify.sh` re-check SHA256SUMS. The scripts contain no network calls and no credential patterns.
- **Bytes** (stdlib Python over the full index and samples):
  - All sha256 values recompute, with no duplicates.
  - Per-sample H0: median 1.82 bits. Runs per sample: median 69.
  - hp rises to a value other than 100 only twice in 34.4M values (0→39 and 12→70).
  - Demos with equal frame counts are different maps, with equal-position fractions of 0.48-0.67 (the 100/0 baseline).
  - The only repeated 600-value prefixes are all-100 openings.
- **Source parameters:** parserParameters, clientName and tickRate were read from the header of every one of the 680 demos. Frame tick spacing was checked in demo 0013db25: 64 ticks for 6,047 of 6,068 gaps.
- **Empty demos:** the 4 zero-output demos were opened and confirmed as partial recordings.
- **Compressibility:** this family sits within corpus norms. 120 of 594 8-bit library families have best_bf ≥ 25.9.
- **Rights:** the pinned LICENSE and README were read. CC-BY-SA has 27 accepted precedents.
- **Novelty:**
  - `novelty.py --type/--instrument/--archive` return 0 matches.
  - The `--terms` hits are substring noise ('esta' inside unrelated ids).
  - `--url` crashes on an unrelated malformed repo URL (Invalid IPv6 URL tool bug). Instead, `datasets/`, `staging/`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` were grepped for pnxenopoulos, awpy, csgo, counter-strike, hltv and esports: no match except this candidate.
- **Open notes:**
  - The extraction ratio is poor: about 1.9% of the 1.79 GB download is kept. This is accepted because the kept signal is per-frame raw state at 34 MB, and hp exists only inside the per-demo JSON.
  - The Online subset (about 2.2 GB, same hp semantics) would fit under the 5 GB cap and is a possible later extension.
  - The ESTA README's LAN round count (18,338) is 1.2% above the 18,118 rounds present in the pinned files. The recipe walks every `gameRounds` entry.
