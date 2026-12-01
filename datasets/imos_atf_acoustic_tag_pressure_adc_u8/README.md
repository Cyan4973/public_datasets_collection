# IMOS ATF acoustic-tag sensor ADC codes (pressure 0.3032 m/code, temperature 0.1569 degC/code), uint8

Source: IMOS Animal Tracking Facility, Australian Animal Acoustic Telemetry
Database, static quality-controlled release 2007-2017,
doi:[10.4225/69/5979810a7dd6f](https://doi.org/10.4225/69/5979810a7dd6f)
(data paper: Hoenner et al. 2018, *Scientific Data* 5:170206).

Animals (mostly sharks) carry Vemco/Innovasea 69 kHz coded acoustic
transmitters. A sensor tag measures depth (pressure) or temperature, quantises
it on board to an 8-bit code, and sends that code in every ping. Fixed VR2W
receivers log each ping they hear. The static release publishes, per tag, every
QC-flagged detection with `sensor_value` = the raw code and
`sensor_unit` = `ADC`.

## Series

| series | TagMetadata selection | deployments selected | content |
|---|---|---|---|
| `pressure_adc_u8` | `sensor_type == PRESSURE`, `sensor_slope` in {`0.3032`, `0.303`} | 184 (V16 101, V16AP 83) | depth code; depth m = 0.3032 x code + intercept (about -1.21) |
| `temperature_adc_u8` | `sensor_type == TEMPERATURE`, `sensor_slope == 0.1569` | 152 (V16 74, V13 60, V9 18) | temperature code; degC = 0.1569 x code + intercept (0 or -5) |

One sample = one transmitter deployment `(transmitter_id, tag_id, release_id)`.
It holds that transmitter's kept codes in source detection order, as raw uint8.
The two series are never mixed. Other calibration slopes (pressure 0.2198,
0.4397, 0.9097, ...; temperature 0.157, 0.1176, ...), `PRESSURE, PINGER`,
accelerometer and pinger tags are excluded.

Pressure deployments by project: Townsville Reefs 82, AATAMS Heron Island 61,
NSW DPI Movements of Coastal Sharks 26, Seven Gill tracking in Coastal
Tasmania 9, Gulf St Vincent 5, One Tree Island 1. Temperature deployments by
project: NSW DPI CEFT 78, Wenlock River Array 30, AATAMS Scott Reef 24, NSW
DPI Coastal Sharks 20.

## Dual-sensor tags (important)

The static release has exactly one CSV per `(tag_id, release_id)`, named after
one of the tag's transmitter IDs. A dual-sensor tag's CSV interleaves both
siblings' detections. For example, `A69-9002-1389_108925440_129681552.csv`
holds 1389 (TEMPERATURE) and 1390 (PRESSURE) rows. The recipe therefore finds
the CSV by `(tag_id, release_id)` and keeps only rows whose `transmitter_id` is
the selected transmitter. 26 pressure and 2 temperature deployments are read
from their sibling's file this way.

## Row rules (build and verify, independently implemented)

- `transmitter_id` == selected transmitter
- `sensor_unit == "ADC"`, `sensor_value` matches `^[0-9]+$` and is <= 255
- `Detection_QC == 1` only (the source's "valid" class: all five QC tests of
  Hoenner et al. pass). 2 (likely valid), 3 and 4 are dropped. QC 2 was
  dropped because, in the shared 256-ID A69-1105 code space, deployments that
  keep only QC-2 rows are code collisions with other projects' tags. For
  example, A69-1105-112/-116 are registered as Shoalhaven Australian Bass but
  are heard only in Sydney Harbour, 134-141 km away, and their codes imply
  water below 5 degC. No other plausibility filter is applied.
- **Duplicate policy:** a row whose exact `(detection_timestamp, sensor_value)`
  pair is already kept for the same transmitter is dropped and counted. This
  happens when one ping is logged twice, e.g. by two receivers with identical
  clock stamps. The same timestamp with a different value is kept.
- File order is kept. Decreasing timestamps are counted, not reordered.
- Nothing is filled: no gap filling, no sentinel values.

Deployment drops: fewer than 1,000 kept values, fewer than 8 distinct values,
or one value above 90 % of the sample. Every drop is listed in
`filtered/<id>/ingest_stats.json`.

Access policy: TagMetadata rows with `is_protected != FALSE` or an
`embargo_date` in the future are skipped. At pin time there are none: all
4,056 rows are `FALSE`, and the latest embargo date is in 2017.

## Files

- `download.sh` fetches and checks `AA_README.txt` (DOI line),
  `TagMetadata.txt` (exact header, pinned size/MD5/SHA-256) and the DOI's
  GeoNetwork record (CC BY 4.0 + acknowledgement text). It then fetches the
  316 CSVs in `scripts/files.tsv` (511,024,950 bytes), each resumable
  (`curl -C -` with stall limits, one `.part` per file), and checks size and
  ETag MD5 for each. Finally it re-derives the selection and checks every CSV
  header and field count.
- `build.sh` runs the synthetic self-test, then `scripts/imos_atf.py build`.
- `verify.sh` runs `scripts/verify_imos_atf.py`. It uses a split-based parser
  and re-implements selection, filters and drops on its own, re-derives every
  byte, and checks the index, the floors and the manifest totals.
- `scripts/discover.sh` documents how `files.tsv` was derived from the S3
  listing and TagMetadata (re-run on 2026-11-30: identical).

## License and required attribution

CC BY 4.0 (AODN GeoNetwork record 0ede6b3d-8635-472f-b91c-56a758b4e091, the
DOI target). Required acknowledgement:

> Data was sourced from Australia's Integrated Marine Observing System (IMOS) -
> IMOS is enabled by the National Collaborative Research Infrastructure
> strategy (NCRIS). The database is a centralised acoustic telemetry data
> repository maintained by the IMOS Animal Tracking Facility and the Australian
> Ocean Data Network (AODN, https://portal.aodn.org.au/).

Citation: Hoenner X, Huveneers C, Steckenreuter A, Simpfendorfer C, Tattersall
K, Jaine F, Atkins N, Babcock R, Brodie S, Burgess J, Campbell H, Heupel M,
Pasquer P, Proctor R, Taylor MD, Udyawer V, Harcourt R (2017). Australia's
continental-scale acoustic tracking database and its automated quality control
process. Australian Ocean Data Network. doi:10.4225/69/5979810a7dd6f.

## Caveats

- The kept signal is small next to the download: 3.7 MB of codes from 511 MB
  of CSV, about 137 bytes of CSV per kept byte. No
  leaner public route exists: the ongoing collection is about 40 GB, and the
  cloud-optimised copy is Parquet of the same rows.
- Breadth (`zlsim gate`, builder re-measure 2026-11-30 after the QC-1
  tightening; the driver re-measures): overall verdict OK.
  `temperature_adc_u8` is novel: the nearest family is GoldenCheetah cycling
  cadence u8 at distance 0.0998 (0 % loss), with own ratio 9.27.
  `pressure_adc_u8` measures as redundant: NCEI ionosonde foF2 u8 is at
  distance 0.0228 with 0.25 % compression loss (own ratio 1.55), and foEs and
  fxI are at 0.033 and 0.046. Byte-wise, the pressure codes behave like an
  existing noisy small-range u8 family.
- The pressure series is dominated by two GBR reef-shark projects.
- The temperature series mixes two intercepts (0 and -5) on one 0.1569 degC
  lattice. The same water temperature therefore maps to codes about 32 apart
  depending on the sensor variant.
- The README says the release is superseded by an ongoing collection. The
  static DOI release is still hosted unchanged.

## Realized scope (build of 2026-11-30, `Detection_QC == 1`)

| series | samples kept / selected | bytes (= values) | values per sample min / median / max |
|---|---|---|---|
| `pressure_adc_u8` | 122 / 184 | 3,041,532 | 1,013 / 10,962.5 / 202,863 |
| `temperature_adc_u8` | 57 / 152 | 696,021 | 1,004 / 4,162 / 136,276 |

Total primary output: 3,737,553 bytes over 179 samples.

- Every drop was for under 1,000 kept values. None was degenerate.
  Pressure: 62 drops (12 with no kept rows, 50 with 1-999). Temperature: 95
  drops (46 with no kept rows, 49 with 1-999). Some temperature deployments
  (e.g. A69-9002-5920/5922, -15337) publish calibrated `°C` values instead of
  `ADC` codes. They have no kept rows and are dropped, not converted. The
  four QC-2-only A69-1105-112/-116/-147/-151 deployments now keep no rows, and
  A69-9002-3079 falls to 929 values.
- Kept pressure: intercept -1.2129 for 119 deployments and -1.213 for 3; slope
  0.3032 for 120 and '0.303' for 2; V16 71, V16AP 51. Projects: AATAMS Heron
  Island 54, Townsville Reefs 51, NSW DPI Coastal Sharks 14, Gulf St Vincent 2,
  One Tree Island 1. Mostly grey reef, bull, blacktip reef and silvertip sharks.
- Kept temperature: intercept 0 for 43 deployments (pooled median code 171)
  and -5 for 14 (pooled median code 209); V16 43, V13 14. Projects: Wenlock
  River (saltwater crocodiles) 23, NSW DPI CEFT 14, AATAMS Scott Reef 11, NSW
  DPI Coastal Sharks 9.
- Duplicate policy hits in kept samples: 741 pressure and 4,133 temperature
  exact (timestamp, value) repeats were dropped. Detection_QC != 1 rows
  dropped in kept samples: 5,041 pressure and 15,683 temperature. No kept
  sample has a decreasing timestamp.
- Saturation is rare: in pressure, code 0 is 0.26 % of values and code 255 is
  0.011 %. The highest mode share is 0.51, for bull shark A69-9002-1465 at code
  0. Its pressure sensor reads 0 for essentially every detection from 2014-12
  to 2016-05 (2,941 of 2,983 kept detections), but for none of its 2,742
  detections from 2010-03 to 2014-02. That points to a stuck or failed sensor,
  not surface time. The sample is kept as the natural record, unchanged.
