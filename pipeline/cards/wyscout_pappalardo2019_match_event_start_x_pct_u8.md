# Wyscout Soccer Match Event Dataset (Pappalardo et al. 2019, Scientific Data, CC BY 4.0): Per-Event Start-Position Pitch X Coordinate on Wyscout's Native Integer Percent Lattice (0-100, in the acting team's attacking direction), Event Order, One Sample per Match (1,941 Matches: 2017/18 Premier League, La Liga, Serie A, Bundesliga, Ligue 1, World Cup 2018, Euro 2016), UInt8

- Candidate id: `wyscout_pappalardo2019_match_event_start_x_pct_u8`
- Width: uint8
- Quantity: The x coordinate of each logged on-ball event's start position (passes, duels, shots, free kicks, etc.). It is the native Wyscout integer percent of pitch length (0 = own goal line, 100 = opponent goal line) and is always expressed in the acting team's attacking direction. Values stay in event order through the match. Duels are logged for both players, which gives paired mirror values (x, 100-x), a distinctive motif.
- Source: https://www.nature.com/articles/s41597-019-0247-7
- Resources: https://github.com/koenvo/wyscout-soccer-match-event-dataset, https://raw.githubusercontent.com/koenvo/wyscout-soccer-match-event-dataset/main/processed/README.md, https://raw.githubusercontent.com/koenvo/wyscout-soccer-match-event-dataset/main/processed/files/1694390.json, https://figshare.com/collections/Soccer_match_event_dataset/4415000
- License: CC BY 4.0
- License evidence: https://www.nature.com/articles/s41597-019-0247-7
- License quote: Data Records: The data sets are released under the CC BY 4.0 License and are publicly available on figshare.
- Natural record: One football match: the complete event log of one match (about 1,640 events), published as one per-match JSON file in the mirror, keyed by Wyscout matchId.
- Estimated samples: 1,941
- Estimated primary values: 3,200,000
- Estimated download bytes: 1,000,000,000
- Estimated primary bytes: 3,200,000
- Decode path: Pure stdlib: json.load on each per-match file, then for each event in d['events'] with a non-empty 'positions' list, emit int(positions[0]['x']) as uint8. Check 0 <= x <= 100 and that every value is an integer. File list: parse the 1,941 'files/<matchId>.json' rows of processed/README.md with a regex, then download from raw.githubusercontent.com with curl.
- Novelty kind: new_source
- Measurement type: sports_event_pitch_location
- Instrument line: wyscout_manual_event_tagging
- Archive collection: github.com/koenvo/wyscout-soccer-match-event-dataset (mirror of figshare collection 4415000)
- Novelty evidence: `novelty.py --terms wyscout pappalardo koenvo` returns nothing anywhere: no recipe, registry, ledger or downstream entry. 'match event' matches only StatsBomb families: statsbomb_open_events_numeric (local, 32-bit) and downstream statsbomb_event_location_x/y (32-bit float, 0-120 yd with 0.1 decimals) and statsbomb_event_second (8-bit). This candidate is a different provider, a different coordinate lattice (integer percent, team-relative direction) and a different width, so it is new_source rather than a new quantity.
- Homogeneity: One provider (Wyscout), one tagging protocol and coordinate convention (integer percent, attacking-direction normalised), one field (start x), all from the 2016-2018 professional men's competitions of a single release. Only start x is emitted; y and end positions are left out to avoid sibling series.
- Risks: (1) Hosting: Zenodo/figshare return 403 from this network, so the download must come from the GitHub mirror koenvo/wyscout-soccer-match-event-dataset. The mirror has no LICENSE file (404); the CC BY 4.0 grant comes from the original Scientific Data article and the figshare record, and CC BY allows redistribution. The judge may want the grant on the exact objects. (2) Thin absolute volume: about 3.2 MB primary behind about 1 GB of JSON (about 510 KB per match). That is above the floors (median about 1,640 values, total far above 10k), but the extraction ratio is poor. (3) Mid-high entropy (probe match: 98 distinct values, H0 6.36, xz 0.865, zlib 0.828), so Strict v2 could pair it with another mid-entropy u8 family; the mirror-pair duel motif is the main distinguishing structure. (4) Rights for Wyscout-derived events are only those of the CC BY release; there is no personal data beyond public player IDs.
- Probe evidence: raw.githubusercontent processed/README.md lists 1,941 match files: England 380, Spain 380, Italy 380, France 380, Germany 306, World Cup 64, Euro 51. GET processed/files/1694390.json (France-Romania, Euro 2016) returned 200, 510,012 bytes. It has keys events/teams/players and 1,641 events; 1,640 have two positions and 1 has one. Start x: min 0, max 100, 98 distinct, H0 6.36 bits, xz ratio 0.865. Head: 50,47,41,32,89,11,85,7,91,100,13,45,80,10,... (duel mirror pairs 89/11, 85/7 visible). Nature article page confirms 'released under the CC BY 4.0 License'.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261220_071926_734852.jsonl`).
