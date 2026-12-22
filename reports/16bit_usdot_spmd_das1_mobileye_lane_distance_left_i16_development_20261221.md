# SPMD DAS1 forward-camera left lane distance int16 development

## Outcome

Accepted `usdot_spmd_das1_mobileye_lane_distance_left_i16`. It is the camera-derived lateral distance from the vehicle to the left lane marking (`DataLane.LaneDistanceLeft`). The UMTRI Data Acquisition System 1 (DAS1) lane tracker recorded it at 10 Hz on the instrumented vehicles of the USDOT ITS JPO Safety Pilot Model Deployment (Ann Arbor, Oct 2012 – Apr 2013).

No other corpus recipe holds a lane-relative lateral position. The nearest USDOT family, `usdot_amcd_bsm_heading_speed_codes_u16`, comes from the same portal and license family but holds V2X message heading and speed codes. Strict v2 measures STRONG; the nearest family is `elexon_bmrs_fuelinst_interconnector_flow_5min_i16`, at fdist 0.637.

## Source and rights

- Portal: data.transportation.gov view `deww-aa3r` ("Safety Pilot Model Deployment Data"), blob `9a19fca6-465a-4247-ad4c-28c67cf7ef8b`, `SPMD.zip`.
  - The archive is 117,346,016,961 bytes: ZIP64 with 46 nested `.csv.zip` members.
- Only these byte ranges are fetched:
  - the central directory tail: 5,021 B
  - the license member: 1,183 B
  - `SPMD/DataLane.csv.zip`: 468,776,014 B, local header at 77,108,188,316
- Pinned integrity:
  - outer CRC32 `0xf6c62834`, 543,415,057 B
  - inner `DataLane.csv` CRC32 `0xa474e248`, 4,067,271,933 B
  - member SHA-256 `7546db04029bad75bba4763977987b5455d465d38e92381d484b128742966a5e`
- License: the archive's own `license and copyright(two months safety pilot).txt` reads: *Data Set "Data Acquisition System 1" / Original Data Source: UMTRI / Copyright owner: UMTRI / License: Creative Commons Attribution-ShareAlike 3.0 Unported*.
  - `DataLane` belongs to the UMTRI `Data*` DAS1 table group. The VTTI DAS2 tables are `HV_*`.
  - The Socrata metadata gives `Rights: public`; the publisher is FHWA.
  - Citation: doi:10.21949/1504482.
  - Share-alike applies to redistributed samples.
- No personal data: `Device` is an anonymous DAS unit id, and no GPS, video or identity is fetched or emitted.

## Shape and conversion

- Natural record: one `(Device, Trip)`. All of its DataLane rows are sorted by `Time` (centiseconds, steps of 10). Rows arrive in out-of-order chunks interleaved across trips.
- Each value is the native code `k = LaneDistanceLeft × 256` on the 1/256 m lattice; the source prints exact `k/256` values with 6 decimals. The lattice assert `|k/256 − x| < 2e-6` holds for all 86,283,013 rows. Values are written as little-endian int16.
- The `-480` code (−1.875 m) is the tracker's hold/default value while the left marking is untracked. It is native and kept.
- Not emitted:
  - `LaneDistanceRight`, the mirrored sibling
  - `LaneHeading`
  - the quality flags
- Whole-trip drop rules (pinned, exact integer comparisons, never merged):

| Rule | Trips | Values |
|---|---|---|
| Fewer than 1,000 values | 1,203 | 494,829 |
| Hold code -480 in ≥80 % of values | 204 | 1,216,138 |
| Most common code in ≥80 % of values | 433 | 15,696,526 |
| Fewer than 64 distinct codes | 2 | 3,853 |

- The "most common code ≥80 %" rule removed only all-zero trips. A source scan showed that 432 of the 433 are 100 % `0` on both left and right, with quality `0|0`, meaning the tracker produced no output.
- There were 0 empty values, 0 exact duplicates and 0 conflicting duplicate times.

## Accepted output

- Source rows: 86,283,013 in 8,008 Device × Trip groups.
- Primary samples: 6,166 from 92 devices.
- Primary values: 68,871,667.
- Primary bytes: 137,743,334.
- Sample size:
  - minimum 1,000 values
  - median 6,215 values (the gate reports 6,214.5)
  - maximum 282,916 values
- Codes:
  - range −2559..2621
  - all 5,119 codes from −2559 to 2559 occur, plus one native 2621 (Device 17103, Trip 832), for 5,120 distinct codes
- Hold share in kept output: 20.84 %.
  - Per trip: median 11.8 %, p95 47 %, maximum 79.7 %.
- Time steps that are not 10 cs: 1 in 68,865,501.
- Aggregate SHA-256 of the samples, concatenated in index order: `8a8270fb37364273008199f27fe65b706bf9c3e3b270af125a5714ca56a6672a`

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `bash verify.sh` myself (full mode, about 5.7 min) and it exited 0.
  - The selftest passed.
  - Index, files and SHA-256 matched.
  - The independent re-derivation (integer decimal arithmetic, text-prefix grouping, set-based dedup, its own keep rules) reproduced every sample byte for byte.
  - `build_stats` and the manifest totals matched.
  - `build.sh` reads only the local member.
  - `download.sh` is curl-only with explicit ranges and re-checks every pin.
- **Bytes:** I decoded 8 random trips plus the largest with `struct`.
  - Values are smooth and lane-relative: 99 % negative, mostly −2.5..−0.5 m.
  - Lane-change jumps of about one lane width occur roughly 3 times per 1,000 frames, outside hold runs.
  - Sample SHA-256s are all distinct.
  - The width is honest: about 13 significant bits in int16.
- **Device groups:** devices 17101 and 17103 carry 33 % of values in all-day trips. They share the lattice, the ±2559 clip and the −480 convention, so they are the same tracker output; their higher hold share and more stationary values reflect how those vehicles operate. I treat this as within-family variation. Their vehicle class is not confirmed: the 840 KB `TripFact` probe uses BSM device ids, which do not cover DAS1 units.
- **Rights:** I read the license text that `download.sh` decoded. I listed the central directory and confirmed `DataLane` is in the UMTRI DAS1 table group. I fetched the Socrata view JSON, which gives `Rights: public`.
- **Novelty:**
  - `novelty.py --url` crashes on another recipe's malformed URL ("Invalid IPv6 URL"), so I checked URLs by grep. The six `data.transportation.gov` recipes are different datasets.
  - The `--terms` search, the breadth-key search and the downstream search return no match.
  - Strict v2 is STRONG with no redundant series, sibling clones, fill warnings or interleave warnings.
- **Minor wording slip:** the manifest says "All 5,120 codes from -2559 to 2559". It should say 5,119 codes plus 2621. The README states it correctly. This is not material.
