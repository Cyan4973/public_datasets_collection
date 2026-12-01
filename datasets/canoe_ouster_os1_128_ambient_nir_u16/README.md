# CANOE Ouster OS1-128 lidar ambient NIR scans (uint16)

Native 16-bit passive ambient near-infrared images recorded by the 128-beam
Ouster OS1 lidar on the UTIAS ASRL CANOE survey canoe, which was driven over a
lake and a reservoir in Ontario in August 2025. One sample is one 10 Hz
revolution: the `ambient` field of all 131,072 points (128 beams x 1024
measurement columns), in the file's stored order.

- Source: `s3://canoe-data` (AWS Open Data Registry, <https://registry.opendata.aws/canoe/>),
  read anonymously over HTTPS.
- Licence: CC BY 4.0 (pycanoe `DATA_LICENSE.md`; AWS registry entry
  `datasets/canoe.yaml`). Attribute the CANOE dataset, UTIAS Autonomous Space
  Robotics Lab.
- Format reference: pycanoe `DATA_REFERENCE.md`, `load_lidar()`.

## Scope

427 scans. 60 scans are spread evenly in time over each of 7 sequences, and
7 come from `canoe-2025-08-21-19-16`, whose lidar folder covers only 72 s.
Kept scans are at least 10 s apart (10.2-236 s depending on sequence length),
so they are not near-duplicates of the 10 Hz stream. The download is
2,126,774,272 bytes and the output 111,935,488 bytes (427 x 262,144). The
extraction ratio is about 5.3 %, because each point record interleaves seven
fields and the bucket offers no field projection.

Sequence names are UTC start times. `canoe-2025-08-21-19-16` is therefore
15:16 EDT, in daylight. Probes of one mid-sequence scan per sequence (40,960
values each) all show rich signal with no zeros:

| sequence | median | p95 | max | distinct |
|---|---|---|---|---|
| 2025-08-20-16-07 | 3,709 | 16,517 | 29,418 | 12,760 |
| 2025-08-20-18-07 | 4,899 | 10,516 | 19,371 | 10,602 |
| 2025-08-21-11-31 | 714 | 6,404 | 14,769 | 6,875 |
| 2025-08-21-14-08 | 1,234 | 4,026 | 52,970 | 5,242 |
| 2025-08-21-19-16 | 3,185 | 10,740 | 28,553 | 11,024 |
| 2025-08-28-14-13 | 1,464 | 4,170 | 5,852 | 4,836 |
| 2025-08-28-14-50 | 985 | 2,471 | 3,525 | 2,957 |
| 2025-08-28-16-15 | 2,040 | 5,380 | 7,328 | 5,658 |

Levels differ between days (sun and cloud), but everything comes from the
same sensor, firmware mode (1024 x 10 Hz, strongest return), field and unit,
so it is one compression regime.

## Record format and stored order

Each `lidar/<timestamp_us>.bin` is a packed numpy structured array of 131,072
records of 38 bytes, `'<dddHQHH'`: x, y, z float64, intensity uint16,
timestamp uint64 (microseconds), reflectivity uint16, **ambient uint16 at
byte offset 36**. The candidate card said offset 34, but that is the
reflectivity field. Every file is exactly 4,980,736 bytes.

The stored order was worked out from the data:

- **Beam-major.** Records 0-1023 carry 1024 strictly increasing timestamps
  that span about 99.9 ms (one revolution, column spacing 83-110 us). Every
  following block of 1024 repeats them exactly, so record index =
  `beam * 1024 + column`.
- **Staggered, not destaggered.** For returned points, the azimuth from xyz
  minus the nominal column azimuth cycles over -12, -4, +4, +12 columns every
  4 beams (the OS1-128 per-beam azimuth offsets). In a destaggered image that
  offset would be constant across rows.
- Row 0 is the top beam: the median elevation of returns falls by about
  0.35 degrees per row (+7.8 degrees at row 40, -1.6 degrees at row 67).
  Lower rows look at water and mostly get no return.
- The timestamp of record 511 equals the file name, matching pycanoe's
  "column floor(M/2)-1".

build and verify check this layout on every scan. Samples keep the stored
order; nothing is destaggered or reordered.

## Conversion

For each scan, bytes 36-37 of every record are copied in file order into one
raw little-endian uint16 sample of shape `[128, 1024]`. Nothing is filtered:
pixels with no laser return have xyz = 0 but still carry a valid ambient
reading, so they are kept. Intensity (at most about 450) and reflectivity
(mostly 0) would be hollow at 16 bits and are not emitted.

## Novelty

The nearest local material is `canoe_oculus_m3000d_imaging_sonar_polar_u8`:
same bucket, but a different instrument and different files (sonar PNGs).
The existing laser-range families hold aerial LAS intensity, scan-angle and
coordinate fields, not passive NIR imagery. The only earlier attempt at this
quantity was `hf_durlar_ouster_os1_128_ambient_nir_u16`. It built cleanly with
zlsim STRONG but was blocked for conflicting licence terms. This recipe uses
an unambiguously CC BY 4.0 source.

## Scripts

- `download.sh`: fetches the licence and format reference (both
  content-checked) and the 427 pinned scans. Downloads resume (`curl -C -`) and
  abort only when a transfer stalls. Each scan is checked for size, MD5 ETag
  and the record-511 timestamp. Bad files are deleted.
- `build.sh`: runs the selftest, checks the layout, extracts ambient by strided
  byte slicing, applies the degenerate rule (fewer than 512 distinct values or
  modal value above 50 % means skip), and writes the samples, `samples.jsonl`
  and `filtered/.../ingest_stats.json`.
- `verify.sh`: re-derives every sample from full `struct` records with an
  independent layout check, then byte-compares the samples and the index
  fields (including the source SHA-256) and checks the manifest counts.
- `scripts/discover.py` documents how `scripts/pins.tsv` was resolved from S3
  listings. It is not run by `download.sh`.
