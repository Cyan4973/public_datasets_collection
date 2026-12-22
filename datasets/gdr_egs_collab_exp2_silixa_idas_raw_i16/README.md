# EGS Collab Experiment 2: Silixa iDAS raw DAS records (int16)

Native signed 16-bit distributed acoustic sensing (DAS) output from the Silixa
iDAS interrogator that monitored EGS Collab Experiment 2 at the Sanford
Underground Research Facility (SURF, 4100 level). One sample is one complete
30 s TDMS acquisition file: 15,000 time steps at 500 Hz x 960 fibre channels
at 1 m spacing (10 m gauge length), kept in the native TDMS order (time-major,
all 960 channels interleaved per time step).

- Source: DOE Geothermal Data Repository submission 1606,
  <https://gdr.openei.org/submissions/1606>, data in
  `s3://gdr-data-lake/egs_collab/experiment_2/DAS/iDAS/` (anonymous).
- License: CC BY 4.0. The submission page is marked "Publicly accessible" and
  its License badge links to <https://creativecommons.org/licenses/by/4.0/>;
  the site footer says content is CC BY 4.0 unless otherwise noted.
- Citation: Rodriguez Tribaldos, V., & Hopp, C. (2024). EGS Collab Experiment
  2: Distributed Fiber Optic Acoustic Data (DAS). Geothermal Data Repository,
  LBNL.

## Selection

The root `iDAS/` prefix holds continuous 30 s files from 2022-03-20 01:21 UTC
to 2022-09-07, with acquisition gaps (2022-05-12..16, 05-20..27,
07-21..25) and a few truncated files at restarts. `discover.sh` (metadata-only
ListObjectsV2) pins 30 files in `sources.tsv`: evenly spaced dates from
2022-03-21 to 2022-09-07, alternating 06:00 UTC (local midnight, MDT) and
18:00 UTC (local noon), taking the first complete file (28,853,248 bytes) at
or after the target time on that date and skipping forward a day through gaps.
This covers quiet night periods and working-hours activity over the whole
campaign, across the four acquisition epochs (file-start millisecond suffixes
`.964`, `.148`, `.669`, `.849`). Excluded: `Terra15/` (float velocity HDF5),
`Optasense/` (different interrogator and rate), `iDAS/preConfigMarch19/`
(pre-configuration tests), and truncated restart files.

Headers checked on all four epochs show the same configuration:
SamplingFrequency 500 Hz, MeasureLength 960 m, GaugeLength 10 m, spatial
resolution 1 m, Acoustic Output "Differential", Unit Calibration 116 nm,
Receiver Gain 73;73;73, Norm Offset -7500, Time Decimation 20 (10 kHz pulse
rate), Start Distance -215.63 m, iDAS 2.6.1.4. The scripts enforce all of
these on every file, so a drifted file fails instead of mixing regimes.
Only timing metadata changes (GPS to IEEE 1588 clock in late May).

## Decoding

`scripts/tdms_reader.py` is a small pure-stdlib NI TDMS reader. It parses every
segment lead-in (`TDSm`, ToC, version 4713, next-segment and raw-data offsets),
the object list with raw-data indices and properties, and the zero padding that
Silixa leaves after the metadata. Each file has one segment with ToC 0x2E
(metadata, new object list, raw data, interleaved), 962 objects (root, group
`/'Measurement'`, channels `'0'..'959'`), every channel `tdsTypeI16`, dim 1,
546 values per chunk, a 53,248-byte header and 28,800,000 raw bytes. The raw
size is not a whole number of 546-value chunks (27.47 chunks), so the row
count comes from the raw size: 28,800,000 / (960 x 2) = 15,000. The reader
handles multiple segments and raw-index reuse, but every observed file has
exactly one segment. Files from the 2022-05-17/18 epoch carry the TDMS
"incomplete segment" marker (next-segment offset 0xFFFFFFFFFFFFFFFF, writer did
not finalize the lead-in). Per the TDMS spec that segment runs to EOF; these
files are full size and must still hold exactly 15,000 rows.

The raw region is little-endian int16 and is written unchanged:
`value[t * 960 + c]` is time step `t`, channel `c`. Nothing is scaled,
transposed, dropped or tiled.

## Material notes

- Physical units are not documented upstream (the formal report is "in
  progress"). The series is declared as native iDAS "Differential" interrogator
  codes (proportional to optical phase rate, i.e. strain rate over the gauge).
  The calibration-related root properties are recorded as metadata only.
- Channel amplitudes are very uneven within a frame. A scout probe of
  2022-03-25 12:01 found per-channel std of about 4,500 on channels 0-60,
  about 2,000 near channels 840-900, and about 25-30 on most other channels.
  The first ~215 m (Start Distance -215.6 m) is likely lead-in cable, and the
  heavy channels are probably cable or loop ends plus injection noise. All 960
  channels are kept, as recorded. In the built 2022-03-21 06:00 sample, 286
  of 960 channels have std > 500 (including both ends, channels 0.. and
  ..959); the channel std percentiles are min 16, median 32, p75 ~1,540,
  p95 ~4,520, max ~5,980. No channel is constant.
- The minimum value -25,736 recurs in every sample. It is rare (12
  occurrences in the 2022-03-21 sample, spread over channels 27-95), so it
  looks like a lower saturation or clip code of the interrogator rather than
  a fill value. It is kept as recorded.
- Neighbouring channels are strongly correlated because the 10 m gauge is
  sampled every 1 m.

## Output

- `samples/<id>/idas_differential_i16/SURF4100__UTC_<stamp>.bin`: 30 files
  x 28,800,000 bytes (14,400,000 int16 values each), 864,000,000 bytes total.
- `index/<id>/samples.jsonl`: one row per sample with the standard fields plus
  layout, dimensions, source key/URL/ETag/SHA-256, acquisition timestamp,
  sample SHA-256, min/max, distinct count, top-value fraction and per-channel
  std summary.
- `filtered/<id>/build_stats.json`: aggregate counts.

## Scripts

- `discover.sh`: documents how `sources.tsv` was resolved (not needed to rebuild).
- `download.sh`: resumable `curl -C -` per file into `.part`. Checks the exact
  size, the S3 multipart ETag (8 MiB parts, confirmed with `?partNumber=` HEAD
  requests), the TDMS layout and the configuration, and records SHA-256 in
  `download_manifest.tsv`. Expected download: 865,597,440 bytes.
- `build.sh`: local only; re-checks SHA-256 and the TDMS layout, then writes
  the samples and the index.
- `verify.sh`: re-parses every source, checks that the sample bytes equal the
  TDMS raw region, recomputes every statistic in the index, and rejects
  constant, low-cardinality, single-value-dominated, mostly-constant-channel
  or duplicate samples. It also checks manifest counts and the 1 GB cap.
