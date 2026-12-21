# UDOT + Panasonic CVDE SPaT signal-group minEndTime uint16 development

## Outcome

Accepted `udot_panasonic_cvde_spat_signal_group_min_end_time_u16`. It is the first traffic-signal controller timing family in the corpus. Each sample holds the SAE J2735 SPaT `minEndTime` TimeMark of one signal group, as broadcast at about 10 Hz by roadside units at three adjacent signalized intersections on N State St, Orem, Utah (`intersection_id` 6308, 6311, 6313), 2025-02-02 to 2025-02-08 UTC.

The family is distinct from the accepted `usdot_amcd_bsm_heading_speed_codes_u16`, which shares only the J2735 standard and the data.transportation.gov portal. That recipe holds vehicle on-board-unit Basic Safety Message heading and speed codes from a different table (eezi-v4pm, 2016). This recipe holds infrastructure SPaT phase end-time marks computed by UDOT signal controllers.

## Source and rights

- Source: USDOT ITS DataHub on data.transportation.gov, Socrata view `iq8k-ytf6`, "SPaT from UDOT and Panasonic Connected Vehicle Data Ecosystem Program".
- Table pin: `rowsUpdatedAt` 1751878801 (2025-07-07), 17,676,329 rows, plus 21 per-intersection-day counts and 495 hourly counts in `scripts/pins.py`.
- Download: 495 gzip SODA CSV hourly shards, projected to `tmstp_utc,msg_id,intersection_states`. Each shard is validated for its exact pinned row count and SHA-256 sidecars are recorded. Total 898,422,978 bytes.
- License: CC0 1.0. The view JSON gives `licenseId` `CC0_10` with termsLink `http://creativecommons.org/publicdomain/zero/1.0/legalcode`, Common Core Rights "public", Publisher US Department of Transportation (ITS JPO), and provenance "official". `download.sh` re-checks the license and `rowsUpdatedAt` on every run.
- Safety: infrastructure broadcasts only, with no vehicle, driver or device identifiers.

## Shape and conversion

- Each source row is one J2735 SPaT message. For each signal group g in 1..8, the value is `intersection_states[signalGroup == g].state-time-speed[0].timing.minEndTime`. The lookup is by key, never by array position. The value is in tenths of a second within the current UTC hour (0..35999).
- When the movement state has no `timing` object, the J2735 "unknown" TimeMark 36001 is written. This happens only with eventState `unavailable`, and for all groups of a message at once. Any other anomaly is fatal in both build and verify: a missing or duplicate group, 0 or 2+ state-time-speed entries, timing without minEndTime, or a value of 36000 or above 36001.
- Natural record: one (intersection, `date_utc`, signal group) timeline in `tmstp_utc` order, with the single table-wide timestamp tie broken by `msg_id`. Written as little-endian uint16.
- `maxEndTime` is not emitted, because it is a near-clone of the same quantity.
- Drop policy, per intersection-day:
  - Degenerate groups are dropped: fewer than 1000 values, a mode covering at least 80%, or fewer than 64 distinct values. None occurred.
  - In ascending group order, a group equal to an already kept group at 85% or more of messages is dropped. This removes the coordinated through-phase twin, group 6, on all 14 days at 6308 and 6313; its equality with group 2 is 0.8977 to 0.9531. The largest kept pair is 0.77.

## Accepted output

- Intersection-days: 21 (3 x 7; 6308 on 2025-02-08 is partial, 487,080 messages, 00:00-14:01 UTC)
- Source messages decoded: 17,676,329
- Group-day samples dropped as twins: 14; degenerate: 0
- Primary samples: 154 (6308: 49, 6311: 56, 6313: 49)
- Primary values: 129,746,995
- Primary bytes: 259,493,990
- Minimum / median / maximum sample: 487,080 / 859,947 / 863,517 values
- 36001 (unknown) values: 1,809,276 (1.39%)
- Strict v2: STRONG. Best depth-3 ratio 54.24 (top op `delta_int`), production gap +2.77%. Nearest family is `snodas_swe_mm_i16` (tr_ood) at fdist 0.68, d_bf 1.40. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** ran `verify.sh` with the full re-derivation, exit 0. It uses an independent no-csv/no-json decoder and requires byte-identical output for all 154 samples, plus download SHA-256, the index, domain, non-degeneracy and manifest totals. `build.sh` reads only local shards.
- **Bytes:** unpacked 13 samples with `struct`.
  - Range is 0..35999 plus 36001, and the 36001 count matches the index.
  - Deltas are mostly 0 and +1. There are about 22 to 40 hour wraps per day, and the most common value covers about 4% of a sample.
  - Against message timestamps on 4 hourly shards: daytime values are mostly plateau targets more than 30 s ahead. Local nighttime is clock tracking during actuated rest (value equals now, or now plus an offset). Both are genuine J2735 semantics, not a proxy.
  - The −1 deltas are decreasing controller ramps. The table has a single timestamp tie, so the build order cannot have created them.
- **Build stats:** confirmed the pairwise-equality claims: 2/6 at 0.8977 to 0.9531, kept pairs at most 0.77, 6311's 3/8 at 0.633 to 0.697.
- **Rights:** read the license fields in the local `view.json` myself. Grep found no credential patterns in any script.
- **Novelty:** ran `novelty.py --url`, `--terms`, `--type`, `--instrument`, `--archive` and `--vocabulary`. There is no SPaT or signal-timing family anywhere, locally or downstream; the only J2735 neighbour is the BSM family. Labelled `new_quantity`, not `new_modality`.
- **Noted, not blocking:**
  - The 0.85 twin threshold was chosen after the build, but it sits in the empty 0.77 to 0.8977 gap.
  - Kept sibling groups share 0.56 to 0.77 of their values, mostly through common nighttime clock tracking. They are still distinct signal-group timelines.
  - Scope is one corridor for one week, which is the whole table.
