# Wyscout match-event start-x uint8 development

## Outcome

Accepted `wyscout_pappalardo2019_match_event_start_x_pct_u8`. For every logged on-ball event (passes, duels, shots, free kicks, fouls, etc.) it keeps the start-position x coordinate on Wyscout's native integer-percent grid. There is one sample per match for every match of the Pappalardo et al. (2019) public Wyscout release.

This is the first Wyscout-provider family in the corpus. The closest existing material is the StatsBomb event locations: the local `statsbomb_open_events_numeric` and the downstream `statsbomb_event_location_x/y`. Those come from a different provider, are stored as 32-bit floats, and use 0–120 yd with 0.1 resolution. This family is integer percent 0–100, in the acting team's attacking direction.

## Source and rights

- Paper: Pappalardo, L. et al., *A public data set of spatio-temporal match events in soccer competitions*, Sci Data 6, 236 (2019), doi:10.1038/s41597-019-0247-7.
- Data: figshare collection 4415000; events = file 14464685, matches = file 14464622.
- Bytes are fetched from the GitHub mirror `koenvo/wyscout-soccer-match-event-dataset`, pinned to commit `ebc4c54c1093c420a81ce442c69e4186fab33bb4` (figshare returns 403 from this network):
  - `raw_data/events.zip`: 77,323,413 bytes; git blob SHA-1 `3bb815c46b4d162f8c57169136a7eb2f9990adbf`; SHA-256 `877e015b716ffdeea18f04418e3f24fed307ed03c37ff305cabe1f47c4822a45`.
  - `raw_data/matches.zip`: 645,097 bytes; git blob SHA-1 `6ce074e25fe04d8ae52e376729a1c3b7d2addc87`; SHA-256 `c8f92bb7533e5c127e043cee764c991b5c25b4f5e70a65be931baae0b1765ce9`.
  - All 14 zip members are pinned by name, size and CRC-32.
- License: CC BY 4.0. The article's Data Records section says: "The data sets are released under the CC BY 4.0 License and are publicly available on figshare". The pinned mirror README lists exactly the two figshare file URLs above as its sources and states "The data sets are released under the CC BY 4.0 License."
- Attribution: both citations are in the manifest and README.

## Shape and conversion

- **Natural record:** one match's event log. Each `events_<competition>.json` array is split into contiguous `matchId` runs; each match must form exactly one run.
- **Value:** for every event, `positions[0].x` is written as a raw uint8.
  - No rescale, no `100−x` flip, no sort by `eventSec`; duels are kept.
  - Duels are logged once per participant, so they appear as adjacent near-mirror pairs (x, ≈100−x).
- **Excluded:** y, end positions, IDs and tags are not emitted.
- **Missing values:** no event lacks a position. A full scan found exactly one out-of-domain value, `events_Italy.json[140843]` (match 2576042, Touch, `[{x:-1,y:47},{x:69,y:12}]`).
  - It is pinned by member, index, matchId and x, then skipped rather than clamped, and counted in the index.
  - Any other invalid x is fatal.
- **Scope checks:** the match set must equal the 1,941 `wyId`s in matches.zip, and the event total must equal the published 3,251,294.

## Accepted output

- Matches: England 380, Spain 380, Italy 380, France 380, Germany 306, World Cup 2018 64, Euro 2016 51.
- Source events: 3,251,294.
- Primary samples: 1,941.
- Primary values and bytes: 3,251,293.
- Smallest, median and largest sample: 1,270, 1,678 and 2,216 values.
- Distinct values: 101 (0..100).
- Aggregate SHA-256 of the sample bytes concatenated in index order: `1d5d5a52d79c7df340dce0d0756f58fcaa8b9b2fed3e1ddde29c83f72670e8ba`.
- Strict v2: STRONG.
  - best_bf 1.165, top operation `zl.field_lz`, gap_pct 0.0.
  - Nearest family: `tr_ood:pathmnist_images_interleaved` (fdist 0.53, d_bf 0.037, c_top3 0.061, not a clone).
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it and it passed in 13 s. Its independent `raw_decode` streaming parser matched all 1,941 samples byte for byte.
- **build.sh:** reads only `.data/downloads`. No credential strings in any script.
- **Bytes:** a stdlib scan of every sample found:
  - range 0–100, H0 6.20–6.57 bits, largest single-value share 1.7–4.4%, zlib ratio 0.79–0.85;
  - peaks at 0 and 100 (the goal lines) and broad modes near 30 and 68;
  - adjacent near-mirror pairs at a median 22% of positions.
- **Independent re-derivation:** I used `json.loads` on `events_World_Cup.json` and `events_Italy.json` from the pinned zip myself. 7 matches (first, middle, last of each, plus 2576042) equal the samples exactly. I confirmed the pinned anomaly in the source, and `eventSec` is monotone within each period.
- **Homogeneity:** one field, unit, grid and tagging process. One caveat: the World Cup and Euro files contain no `Interruption` events (4.1–4.4% of events in the league files). That is a variation in the release's tagging scope, not a change of unit or scale, so it was not repaired. The README's "same Wyscout tagging" wording does not mention it.
- **Rights:** I read the CC BY 4.0 grant myself in the Nature article HTML and in the pinned mirror README. figshare is unreachable (403), so byte identity with figshare rests on the exact match of the published 1,941 matches and 3,251,294 events.
- **Novelty:**
  - `novelty.py --terms` and a repository grep (koenvo, 4415000, DOI) found nothing beyond this candidate.
  - `--type sports_game_records` lists only `chesscom_blitz_games` (16-bit) and `statsbomb_open_events_numeric` (32-bit).
  - Downstream u8 has no soccer family.
  - `novelty.py --url` crashes on an unrelated recipe's bracketed URL (a tooling bug), so I checked URLs by grep instead.
- **Volume:** 3.25 MB is small (13 of 209 accepted 8-bit families are smaller). It is nonetheless the whole public release of raw per-event values, not an aggregate behind a huge download (78 MB compressed, 24:1).
