# Leela Chess Zero (Lc0) test80 Self-Play Training Data (ODbL): Per-Position MCTS Root Visit-Distribution Policy Targets over Legal Moves (V6 training records), Native Float32

- Candidate id: `lczero_test80_selfplay_mcts_policy_f32`
- Width: float32
- Quantity: MCTS search policy target: fraction of root visits assigned to each legal move (sums to ~1 per position), gathered from the 1858-entry float32 probability vector by skipping the -1.0 illegal-move sentinel
- Source: https://storage.lczero.org/files/training_data/test80/
- Resources: https://storage.lczero.org/files/training_data/test80/training-run1-test80-20240401-0017.tar, https://storage.lczero.org/files/training_data/test80/training-run1-test80-20250910-0917.tar, https://lczero.org/blog/2021/06/the-importance-of-open-data/
- License: Open Database License (ODbL) 1.0; individual contents under Database Contents License (DbCL)
- License evidence: https://lczero.org/blog/2021/06/the-importance-of-open-data/
- License quote: This collection of training data for Leela Chess Zero is made available under the Open Database License ... Any rights in individual contents of the database are licensed under the Database Contents License.
- Natural record: One self-play game (one gzip member of an hourly tar = sequence of 8356-byte V6 position records); the series is the concatenated legal-move policy values of all positions in move-index order
- Estimated samples: 6,000
- Estimated primary values: 30,000,000
- Estimated download bytes: 250,000,000
- Estimated primary bytes: 120,000,000
- Decode path: The server does not honour Range: it advertises accept-ranges but returns HTTP 200 with the full ~0.7-1.8 GB body. download.sh must stream curl output through head -c <N> (bounded prefix, as in tools/bounded_url_download.py) for 2-3 pinned hourly tars spread over the test80 run. Python stdlib parses ustar headers (skip directory and zero-size entries, stop at the last complete member), gzip.decompress each member, checks version==6 and input_format, then per 8356-byte record struct.unpack('<1858f') at offset 8 and keeps values != -1.0. Optionally also checks the record tail (root_q/best_q/... 15f, visits u32, played_idx/best_idx u16, policy_kl f32).
- Novelty kind: new_modality
- Measurement type: mcts_search_policy_distribution
- Instrument line: lc0_selfplay_test80_v6_training_records
- Archive collection: storage_lczero_org_training_data
- Novelty evidence: novelty.py --url storage.lczero.org/files/training_data/: no URL matches. Term matches: only chesscom_blitz_games (16-bit game metadata). No registry or ledger entries for lczero, leela or self-play. No MCTS, search-policy or game-engine-training-target type exists in the 449-type vocabulary (closest: symbolic_game_state_grid, nn_weights). Values are rationals k/N_visits with a shared denominator per position and frequent exact repeats (e.g. 0x1.a8de64p-10 repeated within one position), with a per-block sum-to-one constraint: low-cardinality structured floats, not ~1.2x noisy mantissas.
- Homogeneity: Single training run (test80, one network family and search configuration), one record version (V6, input_format 1), one quantity (root visit fraction). Only legal-move entries are kept, so the 98.5% -1.0 sentinel fill does not dominate the series.
- Risks: Rights: ODbL share-alike/attribution (comparable to the OSM geofabrik recipe already accepted). The gathered legal values in [0,1] could still collide with an existing probability-like f32 family; the dense native 1858-vector would instead trigger the >=80% fill warning. Tars are large and range requests are ignored, so downloads must be bounded prefixes. The very high gzip ratio (~40x) means modest download for large decoded volume. Self-play positions repeat opening structure across games (positions 0 identical: 20 legal moves).
- Probe evidence: Directory listing live: 13,229 tars in test80 (2024-04-01..2026-12-16, ~9.4 TB, typical 0.68-1.8 GB). A 4 MB prefix of training-run1-test80-20250910-0917.tar parsed with stdlib: 174 gzip members, e.g. training.1768255802.gz 12,756 B gz -> 518,072 B = 62 records, version 6, format 1. Position 0: 1838 entries == -1.0, 20 legal (max 0.2233); position 40: 35 legal. Tail: visits 301/618, policy_kl 0.016/0.099. Note: the probe's range request was ignored, so ~315 MB was transferred before abort; the payload was deleted.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_044725_783589.jsonl`).
