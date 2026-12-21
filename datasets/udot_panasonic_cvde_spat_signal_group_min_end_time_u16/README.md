# UDOT + Panasonic CVDE SPaT: per-signal-group minEndTime (uint16)

SAE J2735 Signal Phase and Timing (SPaT) messages from three adjacent
signalized intersections on N State St, Orem, Utah (`intersection_id` 6308,
6311, 6313), broadcast at about 10 Hz by Panasonic roadside units fed by UDOT
signal controllers, 2025-02-02..2025-02-08 UTC. Source: USDOT ITS DataHub,
data.transportation.gov view `iq8k-ytf6`, **CC0 1.0** (`licenseId` `CC0_10`
in the view JSON, re-checked on every download).

## Quantity

For each message and each signal group `g` (1..8), the value is
`intersection_states[signalGroup == g].state-time-speed[0].timing.minEndTime`.
This is the J2735 TimeMark at which the current movement state can end at the
earliest, in 0.1 s within the current UTC hour (0..35999). When a state has no
`timing` (eventState `unavailable`), the J2735 "unknown" TimeMark **36001** is
written. Lookup is by `signalGroup` key, never by array position.

The timeline is a piecewise-constant staircase. It holds during fixed
intervals, steps at phase changes, ramps during actuated extensions, follows
the clock while a phase rests (free operation at night), and wraps every UTC
hour. `maxEndTime` is not emitted: it is the same quantity and a near-clone.

## Samples

One sample is one (intersection, UTC day, signal group) timeline in
`tmstp_utc` order. There are 21 intersection-days (6308 on 2025-02-08 is
partial, 487,080 messages) with about 856k-864k messages each. Per
intersection-day:

1. Degenerate groups are dropped: fewer than 1000 values, one value covering
   at least 80% of messages, or fewer than 64 distinct values.
2. In ascending group order, a group equal to an already kept group at
   **≥ 85% of messages** is dropped as a coordinated twin. Example: NEMA
   through pair 2/6 under coordination at 6308 and 6313.

The threshold was first 0.90 and was lowered to 0.85 after the first full
build. Across the 21 days, the 2/6 equality at 6308 and 6313 was
0.8977..0.9531. The highest pair among the remaining groups was 0.77 (3/7 at
6308 on 2025-02-08), and most were 0.56..0.70 (the 1/5, 3/7, 4/8 and 3/8
pairs). Under 0.90, a single day (6313, 2025-02-08, 2/6 = 0.8977) kept its
twin. 0.85 falls in the empty gap between 0.77 and 0.8977.

All decisions and the full pairwise equality matrix go to
`filtered/<id>/build_stats.json`.

Realized output: 154 samples, 129,746,995 uint16 values, 259,493,990 bytes,
median 859,947 values per sample. Group 6 is dropped as a twin of group 2 on
all 14 days of 6308 and 6313. No group is degenerate. 6311 keeps all 8
groups on all 7 days (largest pair 3/8, 0.63..0.70). One `tmstp_utc` tie
occurs in the whole table (6313 on 2025-02-08).

## Download

`download.sh` performs these steps:

1. Checks the license and the `rowsUpdatedAt` pin (1751878801) in the view
   JSON.
2. Compares the live per-intersection-day `count(*)` with the pins.
3. Fetches 495 hourly shards: `$where` on `intersection_id`, `date_utc` and
   a `tmstp_utc` hour window, `$order=tmstp_utc,msg_id`.

Timestamps are checked as non-decreasing, not strictly increasing: the source
contains a few distinct messages (distinct `msg_id`, here with identical
content) that share one `tmstp_utc`, for example two at
2025-02-08T16:30:00.020 for intersection 6313. All such messages are kept in
the API order (tie broken by `msg_id`), `msg_id` must stay unique per
intersection-day, and the tie count per intersection-day is recorded as
`tmstp_ties` in `build_stats.json`.

Shards are fetched three at a time. Each request sends
`Accept-Encoding: gzip` and the shard is stored as `.csv.gz` exactly as
received. The raw text is about 32 GB, so the recipe never uses
`--compressed`. Before a shard's `.part` file is renamed, the shard must
decode fully and contain exactly its pinned hourly row count, because Socrata
can truncate a response while still returning HTTP 200. A shard that fails is
re-fetched whole; validated shards are skipped on re-run through their `.ok`
sidecar. The expected total is about 0.9 GB.

## Build and verify

- `build.sh` uses the `csv` and `json` modules, a multiprocessing pool over
  the intersection-days, and a selftest on synthetic shards first.
- `verify.sh` re-derives every sample without `csv` or `json`. It tiles the
  CSV with a regex, un-doubles quotes by hand, splits each MovementState on
  `"signalGroup"`, and reads `minEndTime` with a regex. It re-implements the
  drop policy and requires identical bytes. It also checks the download
  SHA-256, the index, the TimeMark domain, non-degeneracy, that no samples
  are byte-identical, and the manifest totals. Use `--quick` to skip the
  re-derivation.

## Probe facts (2026-12-21)

- The table has 17,676,329 rows, and `date_utc` always equals the day of
  `tmstp_utc`. `tmstp_utc` is not strictly unique: the download found one
  tie, see above.
- Every message seen in the probes had 8 signal groups, each with exactly
  one state-time-speed entry.
- The `unavailable` state, which has no timing, appears for all groups of a
  message at once: 8.9% of the messages at 6308 during 18:00-19:00 UTC on
  2025-02-04.
- Strict v2 on 21 probe hour-samples gave STRONG: nearest family is
  snodas_swe_mm_i16 at fdist 0.71, production gap −30%.
- Strict v2 on the realized 154 samples (`strict_v2.py gate`, 2026-12-21)
  gave STRONG with no sibling clones, no fill warnings and no interleave
  warnings. Nearest families: snodas_swe_mm_i16 at fdist 0.68, then
  crw_dhw_5km_daily_i16 at 0.71, both with d_bf > 1.1. Best depth-3 ratio
  is 54.2 (top op `delta_int`), production gap is +2.8%.
