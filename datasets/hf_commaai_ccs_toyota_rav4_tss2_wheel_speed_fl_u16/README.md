# commaCarSegments Toyota RAV4 TSS2: front-left wheel-speed codes (uint16)

This recipe decodes the native 15-bit front-left ABS wheel-speed signal of the
Toyota RAV4 TSS2 (2019-21 RAV4 and RAV4 Hybrid, openpilot platform
`TOYOTA_RAV4_TSS2`) from the raw CAN logs in comma.ai's
[commaCarSegments](https://huggingface.co/datasets/commaai/commaCarSegments).
openpilot devices in the fleet logged every CAN frame. commaCarSegments
publishes one-minute segments as `segments/<device>/<route>/<segment>/rlog.zst`:
a zstd-compressed stream of cereal Cap'n Proto `Event` messages.

| series | CAN frame | DBC signal | bits | physical value |
|---|---|---|---|---|
| `rav4_tss2_wheel_speed_fl_u16` | 0xAA (170) WHEEL_SPEEDS, bus 0 (src 0) | `WHEEL_SPEED_FL : 22\|15@0+ (0.01,-67.67) "km/h"` | low 7 bits of byte 2 + byte 3, big-endian | km/h = 0.01·code − 67.67 |

One sample is one segment's sequence of FL codes in log order. The frame rate
differs by vehicle: most kept segments hold about 4,600 values (~77 Hz), some
exactly 6,000 (100 Hz); realized range 3,425-6,227 values (logging can start or
stop mid-minute), written as raw
little-endian uint16:
`samples/<id>/rav4_tss2_wheel_speed_fl_u16/<device>_<route>_seg<NNN>.bin`.
The code is emitted unchanged: no km/h conversion and no offset removal.
6767 is exactly 0 km/h and about 17,800 is 110 km/h. The DBC offset would
allow codes below 6767, but none occur in the realized output (minimum 6767,
maximum 21,404 = 146.4 km/h), so this sensor does not report direction here. Every moving value is above 255, so the 16-bit width is used
honestly.

## Why only FL

The four wheels share one frame, one ECU, one scale, and nearly identical
statistics (symmetric siblings). Emitting FR/RL/RR as well would create
intra-recipe sibling clones, so only the front-left wheel is collected.
`WHEEL_SPEED_FL_FAULT` (bit 23) is not part of the value; it is counted per
sample in the index (`fl_fault_frames`).

## Source and pins

- HF dataset `commaai/commaCarSegments`, revision
  `edb6480d0e0b5775fde7150c01bcdd5b78d0ad32`. All resolve URLs use this
  revision. Each resolve URL redirects to the public xet CDN; no login needed.
- `database.json` (9,389,331 B, sha256 `aa7b9a16…52e2`) lists segments per
  platform. `TOYOTA_RAV4_TSS2` has 11,387 segments from 298 devices and 6,457
  routes; upstream already caps each device at 50 segments.
- Schema: `openpilot/cereal/log.capnp` at openpilot
  `91a66769c5749449798f226acbb2811414018025`.
- Signal layout: opendbc `eb61880739434cb0bfdcef7e2a84d5a907039587`.
  `opendbc/car/toyota/values.py` maps `TOYOTA_RAV4_TSS2` to
  `ToyotaTSS2PlatformConfig`, whose powertrain DBC is
  `toyota_nodsu_pt_generated`. `toyota_nodsu_pt.dbc` imports
  `_toyota_2017.dbc`, which defines `BO_ 170 WHEEL_SPEEDS` and
  `SG_ WHEEL_SPEED_FL : 22|15@0+ (0.01,-67.67)`.
- `small_files.tsv` pins URL, size and SHA-256 of these eight evidence files.
  `segments.tsv` pins path, size and LFS SHA-256 of each of the 2,385 rlogs
  (3,357,763,006 B in total). It was produced by `discover.sh`, which runs the
  selection and then calls the HF `paths-info` API.

## Selection (bounded, deterministic, spread across users)

`scripts/ccs_wheel.py select`, re-implemented independently in
`scripts/verify_ccs.py`:

1. Take exactly `database.json["TOYOTA_RAV4_TSS2"]`. Other keys are excluded
   because they are different platforms or legacy names: `TOYOTA_RAV4H`,
   `TOYOTA_RAV4_TSS2_2022`, `TOYOTA_RAV4_TSS2_2023`, `TOYOTA_RAV4_PRIME`,
   `TOYOTA_RAV4`, and the legacy-name key `TOYOTA RAV4 2019`.
2. For each route, keep the one segment with the smallest
   `sha256("openzl-ccs-rav4-tss2-fl-v1:" + entry)`.
3. For each device, keep the 10 routes with the smallest such keys.

The result is 2,385 segments from all 298 devices. No route contributes more
than one minute and no device more than 10, so a few heavy users cannot
dominate. Taking every one of the 11,387 segments would need about 16 GB of
download for about 120 MB kept. The 2,385-segment plan (3.36 GB) stays under the
5 GB driver cap and yields 24.5 MB of primary output.
`download.sh` and `build.sh` re-derive the selection and require it to equal
`segments.tsv`.

## Decode (schema-exact Cap'n Proto, pure stdlib)

`scripts/capnp_rlog.py` handles standard stream framing, multi-segment
messages, and single and double far pointers. Layout derived from the pinned
`log.capnp`:

- `Event`: `logMonoTime @0 :UInt64` occupies data word 0, and
  `valid @67 :Bool` sits outside the union. All 152 union members are pointer
  types, so they share pointer slot 0. The discriminant is allocated when the
  second union member (@2) is laid out, at data byte 8. Discriminants follow
  ordinal order among the union members, so `initData @1` = 0, `can @5` = 4
  and `sendcan @17` = 16. `ccs_wheel.py check-small` re-derives this order
  from the schema text and fails if it changes.
- `CanData { address @0 :UInt32; dat @2 :Data; src @3 :UInt8; deprecated.busTime @1 :UInt16 }`
  places `address` at data bytes 0-3, `busTime` at bytes 4-5, `src` at byte 6,
  and `dat` at pointer 0. The list is composite (1 data word, 1 pointer).
- Empirical check on a probe segment: 6,601 Events = 6,000 `can`
  (discriminant 4) + 600 `pandaStates` (discriminant 79 = ordinal 81, after
  skipping `valid @67`) + 1 `carParams` (discriminant 67 = ordinal 69). The
  `carParams` message holds the word-aligned Text `TOYOTA_RAV4_TSS2`, as the
  schema predicts. Each segment must contain this text (a platform check, not
  a decode step).
- Kept frames: `address == 0xAA`, `src == 0`, `len(dat) == 8`.
  value = `((dat[2] & 0x7F) << 8) | dat[3]`. Every 0xAA frame also appears on
  src 130 as a second logged copy; those copies are ignored.

Plausibility check: SPEED (0xB4, `47|16@0+ (0.01,0)`) is decoded alongside
the wheel speed. On 7 probe segments, mean FL km/h matched mean SPEED within
0.13 km/h (median) and 0.5 km/h (max). For example, a highway minute gave
FL 108.04 km/h vs SPEED 107.81 km/h. The build records this per sample
(`mean_fl_kmh`, `mean_speed_0xb4_kmh`) and in `ingest_stats.json`.

## Drop rule (identical in build and verify, integer arithmetic)

A segment yields no sample when any of these holds:

- it has no `carParams` event with platform text `TOYOTA_RAV4_TSS2`
  (`drop_no_platform_carparams`);
- more than 1% of its src-0 0xAA frames lack an 8-byte payload
  (`drop_bad_frames`);
- fewer than 1,000 values remain (`drop_below_1000_values`);
- 6767 (0 km/h) makes up ≥ 80% of values, i.e. a parked or standstill minute
  (`drop_standstill_ge_80pct`, avoids fill-dominated samples);
- the sample is constant (`drop_constant`).

`filtered/<id>/ingest_stats.json` records the count per verdict, and verify
reconciles those counts. Duplicate sample payloads are fatal. Partial minutes
are kept as they are: nothing is padded, imputed, resampled or joined across
segments.

## Realized scope (build of 2026-12-21)

- 2,385 planned segments: 2,347 kept, 37 dropped as standstill (6767 in
  ≥ 80% of values), 1 dropped with fewer than 1,000 values (the segment with
  no 0xAA frames, below).
- 297 of 298 devices kept; 12,265,376 values, 24,530,752 bytes.
- Values per sample: 3,425 to 6,227, median 4,665. 1,017 samples hold about
  6,000 values (100 Hz) and the rest about 4,600 (~77 Hz): the WHEEL_SPEEDS
  rate differs between vehicles.
- Codes from 6767 to 21,404; aggregate share of exact 6767 is 6.4%; no frame
  has FL_FAULT set. Median per-sample mean speed is 51.8 km/h.
- Cross-check against SPEED 0xB4 (per-sample mean): median absolute
  difference 0.23 km/h, p95 0.57 km/h.

## Scripts

- `discover.sh`: authoring-time only. Selection plus HF paths-info to
  produce `segments.tsv`.
- `download.sh`: small files (SHA-256 checked), plan check, then resumable
  rlog fetches (`curl -C - --retry 10 --speed-limit 1024 --speed-time 120`,
  no `--max-time`, `.part` files renamed at exact size), 8 in parallel
  (`CCS_PARALLEL`). Each file is validated: size and LFS SHA-256, a zstd
  magic number, a successful decode and at least one `Event.can`. Only a
  SHA-256 mismatch is deleted and refetched (up to 8 rounds); a pinned file
  that fails to decode is fatal. A pinned file with no 0xAA frames is
  accepted as source content and dropped by the build rule, but more than
  1% of the plan without 0xAA frames is fatal. One such segment exists:
  `5d1810b71a682032/00000054--024677785c/8` (540,107 B, LFS SHA-256 matches;
  6,001 can events and the platform carParams, but no 0xAA on any bus).
- `build.sh`: self-test, re-checks the evidence and plan, decodes, applies
  the drop rule, and writes samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `scripts/verify_ccs.py` shares no decode code with the build.
  It re-derives the selection, re-hashes every rlog, re-walks Cap'n Proto
  with its own word-array implementation, re-applies the drop rule, compares
  every sample byte, and checks index fields (min/max from stored uint16),
  build stats, floors and manifest totals.

## License

The dataset card at the pinned revision has `license: mit` in its front
matter, and the HF API `cardData.license` is `mit`. The schema (openpilot)
and DBC/platform definitions (opendbc) are MIT as well, © Comma.ai, Inc.
Keep the MIT notice.

## Novelty

`tools/autocollect/novelty.py --terms commaCarSegments wheel_speed` finds no
recipe, registry, downstream or in-flight staging match. The existing comma
recipes come from other releases and quantities:

- comma2k19: 2016 Civic steering angle and RPM (i16/u16), 2017 RAV4 gas
  pedal (u8), ECEF poses (f64);
- commaVQ tokens (i16);
- commaSteeringControl Audi A3 lateral dynamics (f64).

This recipe is a new source (the commaCarSegments fleet set) and a new
quantity (ABS wheel speed, which no corpus family covers), from about 300
different cars of one platform.

## Caveats

- Extraction ratio is about 1%: roughly 11 KB kept per 1.4 MB rlog. No leaner
  per-signal source exists, and the absolute kept volume is about 25 MB.
- The signal is multi-modal but one regime: exact 6767 runs at stops, smooth
  ramps, and highway plateaus with ±20-code noise. The same unit, lattice,
  DBC and ECU type apply throughout.
- Device and route IDs are comma's pseudonymous dongle/route names, already
  public in the dataset paths. They appear only in file names and index
  provenance.
- `manifest.toml` `sample_count` and `total_size_bytes` are filled in after
  the first build from `ingest_stats.json`.
