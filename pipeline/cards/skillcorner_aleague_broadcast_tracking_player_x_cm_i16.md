# SkillCorner Open Data (MIT): Broadcast Computer-Vision Tracking of 10 Australian A-League 2024/25 Matches at 10 fps, Per-Player Pitch X Coordinate on the Native 0.01 m Lattice as Int16 Centimetres, One Player x Match Track per Sample

- Candidate id: `skillcorner_aleague_broadcast_tracking_player_x_cm_i16`
- Width: int16
- Quantity: Pitch-length (x) position of each player, in metres relative to the centre spot as published to 2 decimals, stored exactly as integer centimetres (range about -5500..+5500). Tracks come from SkillCorner's broadcast-video tracking at 10 fps; frames where the player is off-camera carry SkillCorner's own extrapolated positions (is_detected=false).
- Source: https://github.com/SkillCorner/opendata
- Resources: https://media.githubusercontent.com/media/SkillCorner/opendata/master/data/matches/1925299/1925299_tracking_extrapolated.jsonl, https://github.com/SkillCorner/opendata/tree/master/data/matches, https://raw.githubusercontent.com/SkillCorner/opendata/master/data/matches.json, https://github.com/SkillCorner/opendata/blob/master/LICENSE
- License: MIT License (repository LICENSE, Copyright (c) 2020 SkillCorner), covering the repository contents including data/
- License evidence: https://github.com/SkillCorner/opendata/blob/master/LICENSE
- License quote: The MIT License ... Copyright (c) 2020 SkillCorner. Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files ... to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell ...
- Natural record: One player's complete position track within one match: the time-ordered x of that player_id over every frame in which they appear in player_data, across both periods, taken from the per-match {id}_tracking_extrapolated.jsonl.
- Estimated samples: 260
- Estimated primary values: 12,000,000
- Estimated download bytes: 1,000,000,000
- Estimated primary bytes: 24,000,000
- Decode path: curl the 10 LFS JSONL files from media.githubusercontent.com (anonymous; range GET returned HTTP 206 for 1925299, size 97,091,519 B), pinned by the LFS sha256 oids in the git pointer files. Stdlib json reads one frame per line. For each player_data entry, append x to that player_id's list, convert with round(x*100) to int16 (exact, since the source has 2 decimals), and write one little-endian .bin per (match, player). Frames with null x (pre-kickoff padding) are skipped.
- Novelty kind: new_source
- Measurement type: trajectory_positions
- Instrument line: skillcorner_broadcast_video_cv_tracking_10fps
- Archive collection: github_skillcorner_opendata
- Novelty evidence: novelty.py --terms skillcorner broadcast tracking: no recipe, registry or ledger match for SkillCorner. The nearest material is figshare_dfl_bundesliga_position_tracking_f32, accepted at 32 bits (TRACAB optical, float metres, 25 Hz): a different provider, sensor and width. There is no soccer or sports player tracking at 16 bits in --list-width 16 (statsbomb event location is a 32-bit event field). xsens_anatomical_landmarks_xyz_i16 is body mocap, not pitch-scale team-sport tracking.
- Homogeneity: One series: x only. y is a symmetric sibling and is left out. Same provider, same 10 fps broadcast pipeline, same 0.01 m lattice, same pitch frame, same league and season. Ball x/y/z is left out of the primary (different object, only 10 samples); ball z could at most be a later auxiliary.
- Risks: (1) Strict v2: the tracks are very smooth (second differences near 0, zlib about 1.26 on cm ints), and about 83% of frames in the probe window are extrapolated rather than detected. A smooth-integer regime could collide with xsens landmarks or other smooth 16-bit series. (2) Only 10 matches, so diversity comes from about 260 player-tracks. (3) The license is MIT on the repository rather than a data license. It does cover the data files in the same repo, but a judge may question it. (4) Values are a decimal-to-fixed-point conversion from JSON text (exact, not a remap). (5) Extraction ratio is low (about 25 MB kept from about 1 GB of JSONL), though the absolute volume kept is large.
- Probe evidence: Repo license via gh api: MIT. The tracking JSONL is a git-LFS pointer (oid sha256:48528be4..., size 97,091,519). A range GET on media.githubusercontent.com returned 206. Decoding a 6 MB window (frames around 11,706, period 1) gave 3,471 frames with 22 players each; x values like -37.05, -36.99, ...; cm deltas 6,7,9,10,12...; int16 zlib 1.26; detected fraction 0.18 for the longest track.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_054152_872871.jsonl`).
