# Lichess Open Database (CC0): Rated 3+0 Blitz Games (TimeControl 180+0), Per-Move Remaining Game-Clock Seconds from the PGN %clk Annotations (per game: White's clock sequence, then Black's), Bounded 64 MiB Start-of-Month Prefix of Each Monthly Standard-Rated Export, 2023-2024, UInt8

- Candidate id: `lichess_db_standard_blitz180_clock_remaining_seconds_u8`
- Width: uint8
- Quantity: Remaining chess-clock time in integer seconds after each move (0-180), recorded by the Lichess server for every move of rated 3+0 blitz games. Monotone non-increasing staircases from 180 toward 0 whose step sizes are the players' think times.
- Source: https://database.lichess.org/
- Resources: https://database.lichess.org/standard/lichess_db_standard_rated_2023-01.pgn.zst, https://database.lichess.org/standard/lichess_db_standard_rated_2024-01.pgn.zst, https://database.lichess.org/standard/lichess_db_standard_rated_2024-12.pgn.zst
- License: CC0-1.0
- License evidence: https://database.lichess.org/
- License quote: Database exports are released under the Creative Commons CC0 license. Use them for research, commercial purpose, publication, anything you like.
- Natural record: One monthly standard-rated export (lichess_db_standard_rated_YYYY-MM.pgn.zst, ~31-33 GB). Sample = the clock values of every complete TimeControl "180+0" game with %clk annotations inside a fixed byte-range prefix (first 64 MiB, curl -r 0-67108863) of that month's file, in file (chronological) order. Each game contributes its White clocks then its Black clocks, so the two players' clocks are not interleaved.
- Estimated samples: 24
- Estimated primary values: 69,000,000
- Estimated download bytes: 1,610,000,000
- Estimated primary bytes: 69,000,000
- Decode path: curl -r 0-67108863 the .pgn.zst file. Pure stdlib with Python 3.14: read the leading zstd skippable frame (magic 0x184D2A50, u32 size; observed size 4), skip 8+size bytes, then compression.zstd.ZstdDecompressor().decompress(rest). The truncated tail is handled by dropping the final incomplete game; the zstd CLI also works as a fallback. Split games on blank line + '[Event '. Keep games whose [TimeControl "180+0"] tag matches and that have %clk. Regex [%clk H:MM:SS] gives seconds = h*3600+m*60+s. Emit clocks[0::2] (White) then clocks[1::2] (Black) per game as u8 and assert <=180. Validated on a 2 MiB prefix of 2024-01: 14.8 MB PGN, 1,288 180+0 games, 89,806 clock values (69.7 per game).
- Novelty kind: new_quantity
- Measurement type: game_clock_remaining
- Instrument line: Lichess.org game server move clock (PGN %clk annotations)
- Archive collection: lichess_open_database
- Novelty evidence: novelty.py --terms lichess finds no recipe, registry or ledger entry. 'chess' matches only chesscom_blitz_games (16-bit, game-level ratings/lengths) and lczero_test80_selfplay_mcts_policy_f32 (32-bit MCTS policy), and neither carries per-move clock telemetry. --type game_clock_remaining --archive lichess_database returns 0/0. Neither the local nor the downstream 8-bit lists contain any game-clock or time-control series.
- Homogeneity: Single time control (180+0, no increment), so every game starts at 180 s on the same 1-s lattice. Other controls (60+0, 300+0, 180+2, ...) are excluded because they are different scales or regimes. Same server clock and same PGN field in every sample; one monthly export per sample, 24 consecutive months. Probe: H0 7.25 bits, zlib 0.70, xz 0.57. Sawtooth staircases reset to 180 every ~35 values, with bursty steps (premoves of 0-1 s versus long thinks) and time-scramble tails near 0.
- Risks: (1) Extraction ratio is poor: about 4.3% of decompressed PGN bytes are kept clocks, giving about 69 MB kept for about 1.6 GB downloaded. Lichess offers no leaner per-field export, and the kept volume is still large. The builder could use 48 MiB prefixes or fewer months if the cap is tight. (2) A bounded prefix of the month file is a byte-range cut, not a semantic boundary. It mirrors the accepted bounded-prefix pattern (twemcache), and the last partial game must be dropped. (3) Strict v2 might place decreasing staircases near smooth u8 sensor series (snow depth, ETCO2). The periodic resets and step-size distribution should separate them, but this is unproven. (4) Usernames exist in the PGN headers but are not emitted, so only clock numbers are kept and no personal data is collected. (5) The %clk format is integer seconds in this period; assert no fractional clocks.
- Probe evidence: HEAD: content-length 32,379,325,271 for 2024-01 and accept-ranges bytes. One-byte range GET returned 206 for 2023-01 (33,465,852,948 B) and 2024-12 (31,614,604,286 B). I fetched a 2 MiB prefix of 2024-01 and decoded it with stdlib compression.zstd after skipping the 12-byte skippable frame: 14,811,136 B PGN. TimeControl counts in that prefix: 60+0:1863, 180+0:1290, 300+0:929, 600+0:569, 180+2:543. 1,288 180+0 games with %clk gave 89,806 values, H0 7.25, zlib-9 0.70, xz 0.574. The license text is on the database.lichess.org home page (CC0).

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_140354_193155.jsonl`).
