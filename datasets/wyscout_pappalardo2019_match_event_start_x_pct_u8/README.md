# Wyscout soccer match events (Pappalardo et al. 2019): event start x, uint8

One primary series, `wyscout_event_start_x_pct_u8`: the start-position x
coordinate of every logged on-ball event, one uint8 sample per match, for all
1,941 matches of the public Wyscout release by Pappalardo et al. (2019).

## Source and rights

- Paper: Pappalardo, L. et al. *A public data set of spatio-temporal match
  events in soccer competitions.* Sci Data 6, 236 (2019),
  doi:10.1038/s41597-019-0247-7. In the Data Records section: "The data sets
  are released under the CC BY 4.0 License and are publicly available on
  figshare."
- Data: Pappalardo, L.; Massucco, E. (2019) *Soccer match event dataset.*
  figshare collection, doi:10.6084/m9.figshare.c.4415000. The events archive is
  figshare file 14464685 and the matches archive is file 14464622.
- figshare's ndownloader and API return HTTP 403 from this network. The recipe
  therefore downloads the same two original archives from the GitHub mirror
  `koenvo/wyscout-soccer-match-event-dataset`, pinned to commit
  `ebc4c54c1093c420a81ce442c69e4186fab33bb4` (`raw_data/events.zip`,
  `raw_data/matches.zip`). The mirror README lists exactly these figshare
  URLs as its sources. The mirror has no LICENSE file. It only redistributes
  the CC BY 4.0 objects, and its `processed/` tree splits `events_*.json` by
  `matchId` (`scripts/processor.py`, a pure `itertools.groupby`). This recipe
  uses neither `processed/` nor that script; it reads the original archive.
- Attribution: cite both references above. The only change made here is the
  extraction of `positions[0].x` into uint8.

## Quantity and convention

Each Wyscout event has `positions`, a list of one or two `{x, y}` points
(origin, then destination). From the paper: "The x and y coordinates are
always in the range [0, 100] and indicate the percentage of the field from the
perspective of the attacking team. In particular, the value of the x
coordinate indicates the event's nearness (in percentage) to the opponent's
goal". So x is an integer percent of pitch length in the **acting team's**
attacking direction. The two teams' events are not on a common frame, and no
`100 - x` flip is applied anywhere: the samples come straight from the
original figshare JSON, not from a converted form. Duels are logged once for
each participant, so they often show up as adjacent near-mirror pairs
(x, ≈100−x), e.g. `89, 11, 85, 7` at the start of match 1694390.

Only start x is emitted. y and the end position are left out on purpose, so
the recipe carries no sibling coordinate series.

## Conversion

1. `download.sh`: curl, resumable, with a stall-based speed limit and no
   `--max-time`. Each file is checked by size and git blob SHA-1, its zip
   members by name, size and CRC-32, and every member gets a full CRC pass.
   Total download is 77,968,510 bytes.
2. `build.sh`: for each `events_<competition>.json` (sorted by name):
   decode as latin-1 and `json.loads`, then split the array into contiguous
   `matchId` runs. For each event with a non-empty `positions`, append
   `positions[0].x`, which must be an int or an integral float in [0, 100];
   anything else is fatal. Event order is kept exactly as stored. Events
   with empty `positions` are skipped and counted (none occur in practice).
   A full-archive scan found exactly one out-of-domain value:
   `events_Italy.json[140843]` (match 2576042, a Touch event with
   `positions [{x:-1,y:47},{x:69,y:12}]`). That one event is pinned by member,
   index, matchId and x, skipped rather than clamped, and counted in the index
   as `events_invalid_x_skipped`. Build and verify both require it to appear
   exactly as pinned; any other invalid x is still fatal. The build then checks:
   - the event match set equals the 1,941 `wyId`s in `matches.zip`;
   - per-competition match counts are 380/51/380/306/380/380/64;
   - the total event count equals the published 3,251,294.

   Outputs:
   - samples: `samples/<id>/wyscout_event_start_x_pct_u8/<competition>_<matchId>.bin`;
   - index: `index/<id>/samples.jsonl`, with the standard fields plus
     competition, match_id, source_event_count, events_without_position,
     min/max/distinct and sha256;
   - totals: `filtered/<id>/ingest_stats.json`.
3. `verify.sh`: an independent streaming JSON-array parser (`raw_decode`)
   re-derives every sample and compares it byte for byte. It also checks
   index fields, order, hashes and manifest totals. It rejects samples that
   are constant, have fewer than 20 distinct values, have one value filling
   more than half, are duplicated, or hold fewer than 500 values. Finally it
   checks repository floors and the global 0..100 domain.

## Scope

- 1,941 matches:
  - 2017/18 national leagues: England 380, Spain 380, Italy 380, France 380,
    Germany 306;
  - FIFA World Cup 2018: 64;
  - UEFA Euro 2016: 51.
- 3,251,293 values in total: 3,251,294 events minus the pinned x = -1 event.
  Samples range from 1,270 to 2,216 values, median 1,678.
- 3,251,293 bytes of primary output.

The extraction ratio is about 24:1 against the 78 MB compressed download.

## Novelty

`novelty.py --terms wyscout pappalardo koenvo` finds nothing in recipes, the
registry or downstream. The nearest families are the StatsBomb event
locations: the local `statsbomb_open_events_numeric` (32-bit), and downstream
`statsbomb_event_location_x/y` (32-bit float, 0–120 yards with 0.1
resolution). This series comes from a different provider, uses a different
lattice (integer percent, team-relative direction) and a different width.
