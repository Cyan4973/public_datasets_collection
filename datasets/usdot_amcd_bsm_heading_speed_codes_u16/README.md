# usdot_amcd_bsm_heading_speed_codes_u16

Connected-vehicle **SAE J2735 Basic Safety Message (BSM)** kinematics from the
USDOT ITS Joint Program Office **Advanced Messaging Concept Development
(AMCD)** field test (Virginia, 14-17 November 2016). Source:
data.transportation.gov dataset `eezi-v4pm`, "Advanced Messaging Concept
Development Basic Safety Message" (CC BY-SA 3.0).

There are two primary series, each a single homogeneous scalar:

| series | J2735 element | unit | range |
|---|---|---|---|
| `bsm_heading_code_u16` | DE_Heading | 0.0125 degree clockwise from north | 0..28799 (28800 = unavailable) |
| `bsm_speed_code_u16` | DE_Speed | 0.02 m/s | 0..8190 (8191 = unavailable); observed max about 1360 |

Each sample covers one on-board unit (OBU) for one test drive (`obu_id` x
`test_no`): 10 OBUs (14, 15, 20, 21, 26, 27, 32, 36, 37, 86) x 6 tests = 60
records. Each source row is one **reception event** at the VCC cloud server,
not one unique message: `mode_of_transmission` (87-92) is the ID of the
roadside unit (RSU) that forwarded the BSM, `time_sent` is blank in every
row, and there is no `msgCnt`/`secMark`. A BSM heard by several RSUs
therefore appears once per RSU, a few ms apart, with an identical payload.
The build collapses these relay copies (see below) and keeps the surviving
messages in `time_received` order at their native, irregular cadence (about
10 Hz, with gaps of several seconds and occasionally minutes). Nothing is
resampled. The two series are message-aligned: the heading and speed files
of a record hold the same number of values.

Yaw rate, steering wheel angle, accelerations and position are not emitted.
Yaw rate has only about 150 distinct values, steering is an 8-bit J2735
field, and positions would bring location data with no compression benefit.
They are downloaded only as part of the local **message-identity key** used
to recognise relay copies; they stay in `downloads/` and are never written
to samples, the index or `build_stats.json`.

## Licence and attribution

- Socrata metadata <https://data.transportation.gov/api/views/metadata/v1/eezi-v4pm>:
  `"license": "Creative Commons Attribution | Share Alike 3.0 Unported"`.
- View JSON <https://data.transportation.gov/api/views/eezi-v4pm.json>:
  `"licenseId": "CC_30_BY_SA"`, termsLink
  <http://creativecommons.org/licenses/by-sa/3.0/legalcode>.
- download.sh re-checks both on every run.
- **Attribution**: U.S. Department of Transportation (USDOT) Intelligent
  Transportation Systems (ITS) Joint Program Office (JPO). Recommended
  citation: Advanced Messaging Concept Development Team. (2016). *Advanced
  Messaging Concept Development Basic Safety Message.* [Dataset]. Provided by
  ITS DataHub through Data.transportation.gov. doi:10.21949/1504488.
- **Share-alike**: CC BY-SA 3.0 requires redistributed adaptations (including
  these derived sample files) to carry CC BY-SA 3.0 or a compatible licence,
  with the attribution above.

## Pipeline

1. **download.sh** (curl only)
   - Fetches the metadata and view JSON and checks the licence.
   - Runs a live server-side `count(*)` group-by over `(obu_id, test_no)` and
     requires it to equal the 60 groups and counts pinned in `scripts/pins.py`
     (2,593,113 rows; the table has been frozen since 2018-11-09).
   - Deletes any earlier 6-column exports (`bsm_obuNNN_testT.csv`).
   - Fetches one SODA CSV per group (`bsm16_obuNNN_testT.csv`) with
     `$select=:id,obu_id,test_no,time_received,mode_of_transmission,latitude,longitude,elevation,speed,heading,longitudinal_acceleration,lateral_acceleration,vertical_acceleration,yaw_rate,steering_wheel_angle,brake_applied_status`,
     `$where=obu_id=O AND test_no=T`, `$order=time_received,:id`,
     `$limit=200000`. The largest group has 72,400 rows, so no paging is
     needed.
   - Validates each file before renaming the `.part`: exact header and field
     count, obu/test on every row, unique `:id`, non-decreasing
     `time_received`, numeric or empty numeric fields, and a row count equal
     to the server-side `count(*)`. A truncated or short export fails.
   - Writes SHA256SUMS. The total download is about 460 MB (~178 bytes/row).
2. **build.sh** runs `scripts/selftest.py` (synthetic CSV covering the
   relay-copy cases below, empty, sentinel, bare-integer `"10"`, off-lattice
   and degenerate cases; build and verify must agree with the hand-computed
   codes), then `scripts/build.py`, which does the following per record:
   - **Relay-copy collapse** (`DEDUP_WINDOW_MS = 50` in `scripts/pins.py`,
     half the nominal 100 ms BSM interval). Rows are sorted by
     `(int(time_received), :id)`. The payload key is the raw text of every
     Part-I field (latitude, longitude, elevation, speed, heading,
     longitudinal/lateral/vertical acceleration, yaw_rate,
     steering_wheel_angle, brake_applied_status), excluding `:id`, `obu_id`,
     `test_no`, `time_received` and `mode_of_transmission`. A row is dropped
     as a relay copy if any already-kept message with an identical key was
     received less than 50 ms earlier; the check runs against every kept
     message in that trailing window, so copies interleaved with the next
     message are caught. Rows at the same ms with different payloads are all
     kept (in `:id` order). Identical payloads 50 ms or more apart are kept:
     the OBU repeats a kinematic update in two consecutive 10 Hz BSMs, about
     100 ms apart, which is native behaviour. Self-test cases: one BSM via 2
     RSUs 5 ms apart -> 1 message; via 3 RSUs at +0/+3/+40 ms -> 1; two
     identical BSMs 100 ms apart -> 2; a copy of message k arriving after
     message k+1 but within 50 ms of k -> collapsed; same-ms different
     payloads -> both kept; +49 ms -> collapsed, +50 ms -> kept.
   - Messages with an empty `speed` or `heading` are dropped and counted (none
     observed server-side).
   - `code = round(value / step)` with `|value/step - code| < 1e-6` asserted
     (steps 0.0125 and 0.02). Values like `"10"` and `"0"` parse the same as
     `"359.6250000"`. An off-lattice or out-of-range value rejects the whole
     record.
   - Messages carrying a J2735 "unavailable" code (heading 28800, published
     as `360`; speed 8191, published as `163.82`) are dropped from both series
     and counted. Server-side, only 2 messages have heading 360 (obu 36, test
     4) and none have speed 163.82.
   - **Degenerate records**: a record is dropped whole (both series, values
     never edited) if it has fewer than 1000 messages, if one value covers
     80 % or more of the messages in either series, or if either series has
     fewer than 64 distinct values.
   - Writes `<series>/obuNNN_testT.bin` (uint16 LE), `index/<id>/samples.jsonl`
     (with min/max from the stored values, SHA-256, obu/test) and
     `filtered/<id>/build_stats.json` (per record: source rows, rows and
     kept messages per `mode_of_transmission`, relay copies dropped with a
     delta-ms histogram, missing, sentinel, mode-share, zero-share and
     distinct counts).
3. **verify.sh** runs the self-test again, then `scripts/verify.py`, which
   re-derives every record independently and requires identical bytes:
   - a hand-rolled CSV splitter instead of `csv`
   - a different relay-collapse algorithm: rows bucketed by payload key,
     each bucket's receptions walked in time order with a last-kept
     timestamp, then the kept rows merged and re-sorted by
     `(time_received, :id)`
   - per-record source-row, relay-copy, missing and sentinel counts must
     equal `build_stats.json`
   - exact `Decimal` remainder checks for the lattice

   It also checks the index fields, file sizes, SHA-256, stored-uint16
   min/max, heading < 28800, speed < 8191, heading/speed pairing,
   non-constancy, and the manifest `sample_count` and `total_size_bytes`.

## Character of the material and caveats

Realized build (2026-12-20, from `filtered/<id>/build_stats.json`):

- **Scope**: 60 of 60 records kept, none rejected. 2,593,113 source rows
  become 1,908,669 messages per series (16,593..49,973 per record, median
  about 32,850). That is 3,817,338 bytes per series and 7,634,676 bytes of
  primary output, a small dataset.
- **Relay copies**: 684,442 rows (26.4 %) collapsed, 7.3-37.7 % per record.
  Test 1 has the fewest (7-13 %); tests 4-5 have the most (30-38 %), which
  fits more RSUs being in range at once. Copy time gaps: 55 % at 0-4 ms,
  25 % at 5-9 ms, 11 % at 10-19 ms, 9 % at 20-49 ms. The collapse removes
  rows from every RSU ID (87-92), not one relay alone. Rows -> kept by ID:
  87 639,838 -> 490,731; 88 531,381 -> 311,960; 89 596,124 -> 409,697;
  90 210,709 -> 128,062; 91 236,270 -> 202,414; 92 378,791 -> 365,807.
  The 50 ms window is a judgement call (half the 100 ms BSM interval). A
  genuine repeat of an identical payload less than 50 ms after the previous
  one would also be collapsed; at 10 Hz this should not happen, but the
  source has no msgCnt to prove it.
- **Missing / sentinel**: 0 empty fields; 2 messages with heading 360
  (J2735 unavailable code 28800, obu 36 test 4) dropped from both series.
- **Stationary zeros**: 0 is the mode in every record. Its share is
  30.9-51.2 % for heading (42.0 % overall) and 31.6-52.3 % for speed
  (42.9 % overall). The highest record share is 52.3 %, well below the
  80 % degenerate threshold, so nothing was dropped. These are long runs of
  `0,0` while test vehicles waited. They are kept as received, not edited.
- **Diversity**: 2,100-5,242 distinct heading codes and 904-1,215 distinct
  speed codes per record. The highest speed code is about 1360 (27.2 m/s).
- **Cadence**: irregular. The mean interval per record is 0.13-0.20 s
  (nominally 10 Hz), with gaps of seconds to minutes when no RSU heard the
  vehicle. Values are not resampled, so a jump across a gap is a real
  discontinuity in the stream.
- **Heading wrap**: codes wrap between 28799 and 0 when a vehicle crosses
  north. This is kept as received.
- **Breadth** (`tools/autocollect/zlsim.py gate`, Strict v2): verdict
  STRONG, nothing redundant, no sibling clones, no fill or interleave
  warnings. Heading: own ratio 4.80 (top op `zl.delta_int`), nearest
  feature distance 0.675 (PhysioNet CTU-UHB CTG fetal heart rate u16).
  Speed: own ratio 7.13, nearest 0.428 (gamma-plan dose grid u16, with
  compression loss d_bf 2.18). openf1_rpm appears only at distance 0.84,
  and neither openf1_speed nor any comma2k19 series is among the 10 nearest
  neighbours of either series.

## Novelty

Novelty kind: **new_source**, not new modality. 16-bit vehicle speed already
exists in the corpus (`openf1_speed` in `openf1_belgium_2023_car_data_native`),
and comma2k19 CAN carries i16 vehicle signals. What is new is the source: SAE
J2735 V2X Basic Safety Message codes (DE_Heading, DE_Speed) from a
connected-vehicle field test; no J2735 data is in the corpus.
