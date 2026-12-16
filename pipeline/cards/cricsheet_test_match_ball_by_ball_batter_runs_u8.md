# Cricsheet Men's Test Match Ball-by-Ball Data (ODC-By): Runs Scored off the Bat per Delivery (0-6, occasionally 7+ on overthrows), Delivery Order Across All Innings, One Sample per Test Match (907 matches), UInt8

- Candidate id: `cricsheet_test_match_ball_by_ball_batter_runs_u8`
- Width: uint8
- Quantity: Runs credited to the batter on each delivery (Cricsheet JSON innings[].overs[].deliveries[].runs.batter), in match delivery order: integers mostly 0-6, rare larger values from overthrows/all-run boundaries. Extras and wickets are not included.
- Source: https://cricsheet.org/downloads/
- Resources: https://cricsheet.org/downloads/tests_male_json.zip, https://cricsheet.org/format/json/, https://cricsheet.org/licensing/
- License: Open Data Commons Attribution License (ODC-By 1.0)
- License evidence: https://cricsheet.org/licensing/
- License quote: Cricsheet data is licensed under 2 different licenses, each applying to different data. Most of the data is covered by the Open Data Commons Attribution License, whereas the XML match data alone is available under the Creative Commons Attribution 4.0 International License.
- Natural record: One Test match JSON file (one complete multi-day match, all innings in order) per sample. Tests have roughly 1,000-2,700 deliveries, so the median clears the 1,000-value floor. ODIs/T20s (≤ ~600 balls) would not and are excluded.
- Estimated samples: 907
- Estimated primary values: 1,900,000
- Estimated download bytes: 17,100,121
- Estimated primary bytes: 1,900,000
- Decode path: download.sh: curl -fL tests_male_json.zip (17,100,121 bytes; pin size/sha256). Python stdlib zipfile + json: for each <match_id>.json (907 entries), iterate innings -> overs -> deliveries in file order and emit runs['batter'] as uint8 (assert 0 <= v <= 255). Skip super overs if any (absent in Tests). One .bin per match; README.txt/LICENSE.txt in the zip are ignored.
- Novelty kind: new_source
- Measurement type: sports_game_records
- Instrument line: cricsheet_ball_by_ball_scorecard (volunteer-transcribed official ball-by-ball match data)
- Archive collection: cricsheet.org/downloads
- Novelty evidence: novelty.py --url https://cricsheet.org/downloads/ --terms cricsheet cricket: no URL, recipe, registry, ledger or downstream matches. The sports_game_records type has only chesscom_blitz_games (16) and statsbomb_open_events_numeric (32). No per-delivery or per-play outcome stream exists at any width. In the sports focus domain.
- Homogeneity: Men's Test matches only (one format, red-ball multi-day cricket, same laws and scoring unit). Women's Tests (25) and ODIs/T20s are excluded (different format and scoring regime). Domestic multi-day matches (2,260 men's) are a possible homogeneous extension but were left out to keep one competition. Single series: batter runs only (no total/extras sibling).
- Risks: (1) Low-entropy material: about 70% zeros, H0 around 1.3 bits, near-iid. It resembles the near-degenerate shape that screened out nrc_power_reactor_daily_power_pct_u8, though it is less mode-dominated and has a distinctive non-monotone pmf (spikes at 4 and 6). (2) Thin absolute volume, about 1.9 MB total (whole population taken). (3) Strict v2 could clone it against small Poisson-like count streams (e.g. dandi_001201_link_utah_threshold_crossings_u8) or other low-cardinality code streams. (4) Delivery counts per match are estimated from JSON sizes (median uncompressed 656 KB), not counted.
- Probe evidence: One-byte range GET with -L on tests_male_json.zip returned 206. HEAD content-length 17,100,121. The zip central directory (read from a 200 KB tail range) has 909 entries: 907 match JSON files plus README.txt and LICENSE.txt, median uncompressed JSON 656,470 bytes, total 586 MB uncompressed. The downloads page lists Test matches: 907 men / 25 women. The licensing page quote is above, and the JSON format page documents the deliveries[].runs {batter, extras, total} objects.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_083005_413926.jsonl`).
