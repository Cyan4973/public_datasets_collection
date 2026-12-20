# ESTA Esports Trajectory and Action Dataset (Xenopoulos et al., CC BY-SA 4.0): Professional CS:GO LAN Matches Parsed from GOTV Demos with awpy, Per-Player Health Points (hp 0-100) at the 2 Hz Game-Snapshot Cadence Across All Rounds, One Player-Match Timeline per Sample, UInt8

- Candidate id: `github_esta_csgo_lan_player_health_timeline_u8`
- Width: uint8
- Quantity: Server-side player health points (integer 0..100, 0 = dead) sampled from each parsed game frame (parseRate 64 ticks on 128-tick servers, about 2 frames per in-game second), in frame order across all rounds of one professional match map
- Source: https://github.com/pnxenopoulos/esta
- Resources: https://github.com/pnxenopoulos/esta/tree/main/data/lan, https://raw.githubusercontent.com/pnxenopoulos/esta/main/data/lan/0013db25-4444-452b-980b-7702dc6fb810.json.xz, https://raw.githubusercontent.com/pnxenopoulos/esta/main/LICENSE, https://raw.githubusercontent.com/pnxenopoulos/esta/main/README.md
- License: CC-BY-SA-4.0
- License evidence: https://raw.githubusercontent.com/pnxenopoulos/esta/main/LICENSE
- License quote: The repo LICENSE file (it holds the data/ files) begins: 'Attribution-ShareAlike 4.0 International'. The README badge reads 'license-CC BY SA' and links to https://creativecommons.org/licenses/by-sa/4.0/.
- Natural record: One parsed demo file (data/lan/<uuid>.json.xz = one professional match map). Inside it, the hp sequence of one player (keyed by steamID) over every frame of every round, in frame order. That is one sample per (demo, player), 10 per demo. Splitting inside a record, not concatenating records.
- Estimated samples: 6,800
- Estimated primary values: 40,000,000
- Estimated download bytes: 2,000,000,000
- Estimated primary bytes: 40,000,000
- Decode path: Pure stdlib: lzma.open(file) then json.load. Walk gameRounds[*].frames[*]; for side in ('t','ct'), for player in frame[side]['players'], append int(player['hp']) to a per-steamID list. Players swap sides at halftime, so key on steamID, not slot. Emit each player's list as uint8 (assert 0<=hp<=100). Never emit steamID or name.
- Novelty kind: new_modality
- Measurement type: esports_player_health_state
- Instrument line: CS:GO GOTV server demo recordings parsed with awpy (2 Hz game-frame snapshots)
- Archive collection: github_pnxenopoulos_esta
- Novelty evidence: novelty.py (run through a /tmp wrapper because one recipe URL in the repo makes urlparse raise 'Invalid IPv6 URL') finds no match for csgo / counter-strike / awpy / hltv in recipes, registry, ledger, downstream or downstream_registry. The only github.com hits are host-level. --type esports_player_health_state and --archive github_pnxenopoulos_esta both return 0. The corpus has no esports or game-state player telemetry at any width; the nearest are hf_slippi_melee_gcc_raw_stick_x_i8 (controller input) and sports_game_records (match-level tables).
- Homogeneity: LAN subset only: 680 demos, July 2021 to May 2022, top LAN tournaments, same awpy parser parameters (parseRate 64, 128-tick GOTV). One quantity: integer hp on one 0..100 lattice, same game rules in every file. The Online subset (878 demos) is left out to keep one server/network regime and stay under the download cap. It could be a later extension, since hp semantics are identical.
- Risks: (1) Fill and entropy: in the probe, hp=100 was about 56% and hp=0 about 28%. That is below the 80% fill warning, but H0 is low (about 2 bits). The material is a structured staircase (reset to 100 each round, damage steps, 0 after death), so its compressibility is regime-specific. Strict v2 could still match it to run-heavy low-cardinality u8 families (metropt digital states, bike availability, okta). (2) Rights: the CC BY-SA 4.0 grant covers the parsed JSON in the repo. The underlying GOTV demos come from HLTV/Valve. Share-alike attribution has to be carried. (3) Privacy: the files hold pro players' public handles and steamIDs. The recipe must emit only hp. (4) Each file is about 1-3 MB compressed (3,200,892 bytes probed) and 50-75 MB decompressed. The builder should parse one file at a time. (5) A few demos may have disconnects or missing frames, which give short player timelines. Drop players with fewer than 1,000 frames.
- Probe evidence: HEAD on raw.githubusercontent.com/.../data/lan/0013db25-...json.xz returned HTTP/2 200, content-length 3200892, with no git-LFS indirection (repo has no .gitattributes). The GitHub tree page for data/lan reports totalCount 680. A 256 KiB range GET decompressed incrementally with lzma to 6.02 MB of JSON (mapName de_overpass, tickRate 127, parseRate 64). It held 4,833 hp values: top codes 100:2699, 0:1367, 38:182, 97:154, 39:100. Extrapolated to the full file that is about 59k hp values per demo, about 5.9k per player. The ping field was constant (5) in this LAN demo, so it was rejected as degenerate. The LICENSE file text was fetched.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261220_003816_845543.jsonl`).
