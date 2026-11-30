# IDEAM Munchique C-band radar, PRECA volumes: Signal Quality Index (DB_SQI), uint8

The per-bin **Signal Quality Index** recorded by the Vaisala/Sigmet IRIS
signal processor of IDEAM's Munchique C-band dual-polarization Doppler radar
(Cauca, Colombian Andes). IDEAM publishes every IRIS RAW volume in the public
AWS Open Data bucket `s3-radaresideam` (`l2_data/YYYY/MM/DD/Munchique/`).

SQI is the processor's normalized lag-1 autocorrelation magnitude,
`SQI = |R1| / R0`, estimated for every range bin from the pulse train of each
ray. It is a continuous coherence estimate between 0 and 1: receiver noise
gives small values (about 1/sqrt(pulses)), coherent echo from precipitation,
clouds, ground clutter or clear-air scatterers gives values near 1. IRIS
stores it as the native one-byte type `DB_SQI` (data type 18):

| code N | meaning |
|---|---|
| 1..254 | SQI = sqrt((N - 1) / 253), so 0 .. 1 on a square-root scale |
| 0 | no data (IRIS convention) |

Unlike the reflectivity, velocity and polarimetric moments in the same files,
SQI is not thresholded by IRIS, so every bin carries a value. In the probed
volumes code 0 never occurs, 254 distinct codes occur, and the most common
code (2, receiver noise) covers about 10% of a volume. The codes are written
unchanged; the recipe does not convert them to floats.

## Sample

One sample = one complete PRECA volume: 4 PPI sweeps (elevations 1.5, 2.4,
3.1 and 5.1 deg) x 360 rays (1 deg) x 747 range bins (300 m, 1 km .. 224.5
km) = 1,075,680 uint8 values, in (sweep, ray, bin) order. Rays are kept in
the order IRIS stored them in the file; no re-gridding, sorting or tiling.

## Scope

- 88 volumes, one per sample, 1,075,680 values each: 94,659,840 primary
  bytes. 103 volumes were downloaded; 15 were excluded at build as no-echo
  volumes (see Missing values and exclusions).
- Download: 103 IRIS RAW files, 311,095,296 bytes (2.4-5.6 MB each).
- The kept volume starts run from 2022-05-01 00:01 to 2026-09-27 06:01 UTC:
  24 at 00 UTC, 18 at 06, 19 at 12, 19 at 18, and 8 at other hours when the
  target hour had no PRECA. They span 33 distinct months, every calendar month
  (4 to 12 volumes each), and both the wet seasons (March-May,
  September-November) and the dry seasons of the Andean bimodal regime. Two
  radar outages leave gaps: about 2023-02..2024-01 and 2025-07..2025-11.
- The natural population is much larger (PRECA runs every 5 minutes in
  precipitation mode, on the order of 10^5 volumes in the window). About 100 MB is
  enough for downstream selection, so the recipe takes one volume per 10-day
  window.

## Selection (discover.sh, metadata only)

`scripts/discover.py` issued only S3 listings, 12 KiB range GETs (the two IRIS
header records) and HEADs:

1. Target dates every 10 days from 2022-05-01 to 2026-10-31. The target hour
   cycles 00, 06, 12, 18 UTC from one target to the next, so the diurnal
   cycle (local time UTC-5) is sampled evenly.
2. For each target, list the day's Munchique directory, take the target
   hour's files of at least 1.8 MB in time order (a probe-cost limit only:
   PRECA volumes are 2.4-5.6 MB) and read the header of up to three of them.
   The first file whose header matches the pinned configuration (below) is
   chosen. If the hour has none, the following hours, then up to four
   following days, are tried, so each pick stays inside its 10-day window.
3. Targets with no matching volume within that window are recorded as misses
   in `discover_misses.txt`. Most misses are radar outages (no Munchique files
   at all for days or weeks, e.g. most of April-August 2023); a few are
   surveillance-only periods in which IRIS runs only the SURVP task.

`sources.tsv` pins each object's target, volume start time, key, size, ETag
(single-part MD5), S3 version id and versioned URL. `download.sh` fetches by
version id and rejects any payload whose size, MD5, header or SQI decode does
not match.

## Homogeneity

One radar (Munchique, `CEM*` files), one IRIS task (PRECA), one data type
(DB_SQI, 8 bits), one encoding (IRIS RAW run-length coding), one geometry and
one signal-processor configuration. Every volume must carry exactly:

- task `PRECA`, site and hardware name `munchique`, IRIS version 9.0;
- PPI-full scan mode, 1 deg angular resolution, 4 sweeps at 1.5/2.4/3.1/5.1 deg;
- range: first bin 1 km, last bin 225 km, 747 output bins of 300 m;
- DSP: PRF 665 Hz, pulse width 1.00 us, single-PRF (multi-PRF mode 0),
  36 samples per ray;
- the 12-type data mask {1, 2, 3, 4, 5, 14, 16, 18, 19, 55, 71, 73}, with
  DB_SQI 8-bit and 360 rays in every sweep; 4 completed sweeps; the
  product size field equal to the file size.

The window starts in May 2022 because the archive's configuration drifts:

| period | Munchique tasks | notes |
|---|---|---|
| 2020 .. 2021-05 | SURVEILLANCE, VOL_A, VOL_B, WIND | different elevations and 831/832 bins; excluded |
| 2021-06 .. 2022-03 | SURVP, PRECA, PRECB, PRECC | PRECA geometry as pinned, but multi-PRF mode 3 (and 32 samples in 2021-06); excluded because SQI noise statistics depend on the pulse scheme |
| 2022-05 .. 2026 | SURVP, PRECA, PRECB, PRECC | **used** (single-PRF, 36 samples) |

PRECB (6.4/8.0 deg, 581 bins), PRECC (10/12.5/15 deg, 654 bins) and SURVP
(0.5 deg, 994 bins) share the directory and are never downloaded. Other IDEAM
radars (Barrancabermeja, Bogota, Carimagua, Corozal, Guaviare, San Andres,
Tablazo, Santa Elena) are not mixed in.

## Decode

`scripts/iris_raw.py` (pure stdlib) follows the IRIS RAW product layout:
6144-byte records; record 0 `product_hdr`, record 1 `ingest_header` (task,
site, range, scan and DSP fields read from it); records 2+ each start with a
12-byte `raw_prod_bhdr` (record number, sweep number, ...), and the remaining
6132 bytes of all records of a sweep concatenate into the sweep payload. The
payload starts with one 76-byte `ingest_data_header` per data type
(bits per bin at +36, data type at +38), followed by 16-bit little-endian
run-length coded rays cycling through the data types in header order: a word
with bit 15 set announces `w & 0x7FFF` literal words, `1` ends a ray, any
other value is that many zero words. A decoded ray is a 6-word header
(azimuth/elevation start and end, bin count, time) plus the bins; for 8-bit
data 747 bytes (374 words, one pad byte). The SQI rays are selected by the
position of type 18 in the sweep's header list, never by an assumed order.
A ray that decodes to nothing is a missing ray (would be zero-filled and the
volume excluded, see below).

`scripts/selftest_iris.py` runs before every download, build and verify. It
encodes synthetic sweeps with an independent run-length encoder (including
single zero words, long zero runs, missing and short rays, shuffled type
order, odd bin counts) and splits the payloads across 6144-byte records so
that runs straddle record boundaries, then checks the decoder output
byte-for-byte. During authoring the decoder also matched the scout's
independent parser byte-for-byte on two real Munchique volumes, and
`scripts/verify_sqi.py` contains a second, independent byte-level decoder
used by `verify.sh`.

## Missing values and exclusions

Code 0 (no data) is kept in place. A volume is excluded at build time (and
the same rule is re-derived by verify) if any SQI ray is missing or short, if
more than 1% of its values are code 0, if it has fewer than 64 distinct
codes, if fewer than 0.1% of its bins have code >= 64 (SQI >= 0.50), or if
its bytes duplicate an earlier volume. Exclusions are listed in
`filtered/<id>/build_stats.json`.

The 0.1% rule removes no-echo volumes. 15 of the 103 downloaded volumes
(11 of them between 2022-06 and 2023-01, then 2024-04-30, 2024-05-10,
2024-09-07 and 2025-05-05) hold receiver noise only: about 80-100 distinct
codes, mean code about 8.1, and only 0.006-0.012% of bins at code >= 64. They
show no precipitation and not even ground clutter, which a radiating C-band
radar in the Andes always sees, so the transmitter was presumably not
radiating while the receiver and IRIS kept producing volumes. Every operating
volume has at least 0.37% of bins at code >= 64, so the threshold sits well
inside the gap. Clear-air operating volumes (for example 2024-10-17 or
2025-02-14, about 0.45% of bins at code >= 64 and 205-208 distinct codes) are
kept. No other rule fired.

## Files

- `discover.sh`, `scripts/discover.py`: metadata-only resolution of `sources.tsv`
- `download.sh`: versioned, resumable fetch with size/MD5/IRIS checks
- `build.sh`, `scripts/sqi_tool.py`, `scripts/iris_raw.py`: decode and emit samples
- `verify.sh`, `scripts/verify_sqi.py`: independent re-derivation and checks

## License

CC BY 4.0, per the AWS Open Data Registry entry `ideam-radares`
(`License: Creative Commons Attribution 4.0 International (CC BY 4.0)`,
resource `arn:aws:s3:::s3-radaresideam`). Attribute IDEAM (Instituto de
Hidrología, Meteorología y Estudios Ambientales, Colombia).
