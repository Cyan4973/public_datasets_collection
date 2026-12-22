# Slippi Public Dataset v3.7 (CC0, ~94k Super Smash Bros. Melee Tournament Replays): Per-Frame Character Damage Percent from Slippi Post-Frame Update Events (0x38 offset 0x16, big-endian float32, 60 fps; piecewise-constant plateaus that step on each hit, reset on stock loss, non-integer stale-move damage), One Sample per Player-Game, Replay Files Disjoint from the Accepted Stick-X Recipe, Native Float32

- Candidate id: `hf_slippi_melee_post_frame_damage_percent_f32`
- Width: float32
- Quantity: Damage percent of each character as computed by the game engine, recorded every frame in Slippi post-frame update events. It is a piecewise-constant float32 that holds steady between hits, jumps by fractional amounts that depend on move staling, and resets to 0.0 on each stock loss. Optional second primary from the same events, a different process rather than a sibling axis: the action-state frame counter (offset 0x22, float32 sawtooth of +1.0 ramps that reset per action, with fractional speeds).
- Source: https://huggingface.co/datasets/erickfm/slippi-public-dataset-v3.7
- Resources: https://huggingface.co/datasets/erickfm/slippi-public-dataset-v3.7/resolve/c82be5f6e43f3388555cfe0cf8652580601f396d/README.md, https://huggingface.co/api/datasets/erickfm/slippi-public-dataset-v3.7/tree/c82be5f6e43f3388555cfe0cf8652580601f396d, https://huggingface.co/datasets/erickfm/slippi-public-dataset-v3.7/resolve/c82be5f6e43f3388555cfe0cf8652580601f396d/BOWSER/Game_20190629T161650.slp
- License: CC0-1.0
- License evidence: https://huggingface.co/datasets/erickfm/slippi-public-dataset-v3.7/resolve/c82be5f6e43f3388555cfe0cf8652580601f396d/README.md
- License quote: Dataset card YAML 'license: cc0-1.0', ending 'CC0 1.0 — Public domain. Use however you want.' The accepted recipe hf_slippi_melee_gcc_raw_stick_x_i8 already verified this card (sha256 70d989a4...) and quotes the compiler altf4's CC0 release.
- Natural record: One replay (.slp) x one human player port: the full per-frame post-frame percent stream for that player, game start to end, follower (Nana) frames excluded.
- Estimated samples: 2,000
- Estimated primary values: 19,500,000
- Estimated download bytes: 2,340,000,000
- Estimated primary bytes: 78,000,000
- Decode path: Same pure-stdlib path as the accepted Slippi recipe. Find 'raw[$U#l' in the UBJSON header and read the big-endian u32 length. Parse the 0x35 Event Payloads table (command byte to u16 payload size), then walk the events. For 0x38 post-frame records: player = rec[4], is_follower = rec[5], percent = struct.unpack('>f', rec[0x15:0x19]) where rec excludes the command byte (spec offset 0x16). Emit '<f4' per player. Selection: the same LFS-SHA-256-sorted list of 94,380 files, ~1,000 picks taken at even intervals midway between the 1,200 accepted picks, excluding every file in the accepted sources.tsv.
- Novelty kind: new_quantity
- Measurement type: esports_player_health_state
- Instrument line: Super Smash Bros. Melee NTSC 1.02 game engine post-frame character state, recorded at 60 fps by Project Slippi (replay spec 2.x-3.x), public tournament sets
- Archive collection: huggingface
- Novelty evidence: The archive is already used: hf_slippi_melee_gcc_raw_stick_x_i8 (8-bit pre-frame controller stick X, 1,200 replays). This candidate takes a different quantity (game-engine damage state, not human controller input), from different event records (post-frame 0x38 vs pre-frame 0x37), at a different width, from a disjoint set of replay files. No 32-bit game-state float family exists. esports_player_health_state has only CS:GO health u8. game_controller_analog_input is only the 8-bit stick.
- Homogeneity: One engine (SSBM NTSC 1.02), one field, one unit (percent), and one update rule across all player-games. Characters differ only in which moves cause the jumps. One component per series; position x/y and shield are deliberately not bundled.
- Risks: (1) Same-source objection: the judge may count this as another column of the already-accepted archive, even though the replay files are disjoint and the quantity differs. (2) Very low entropy: probe player 0 had 4 runs in 1,128 frames. A full game should have roughly 100-300 runs per ~10k frames, but the series may look near-degenerate. No single value is expected to reach 80%. (3) Download about 2.3 GB for ~1,000 replays; this can be cut to 600 replays (~1.4 GB, ~1,200 samples) if the byte cap requires it. (4) Replay metadata holds player tags; as in the accepted recipe, emit numbers only and name files by hash.
- Probe evidence: HF tree API answers at the pinned revision. A 256 KB range GET of BOWSER/Game_20190629T161650.slp, parsed with a stdlib script, gave 1,128 post-frame records per player in that prefix. Player 0: percent distinct {0.0, 4.5523, 8.5523, 15.5523}, 4 runs, 979 of 1,128 non-integer. Player 3: 7 distinct values (8.0, 13.0, 17.2, 17.55, 19.2, 27.55), 8 runs. The action-state frame counter shows +1.0 ramps (8.0, 9.0, ... 37.0) resetting to 0/1/-1, with fractional steps (15.05, 18.06, 21.07).

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_32bit/scout.20261222_091223_936017.jsonl`).
