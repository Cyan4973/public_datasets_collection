# Movebank greylag goose training flights: e-obs raw ACC codes (uint16)

Source: Movebank Data Repository package
[doi:10.5441/001/1.1n4d187p](https://doi.org/10.5441/001/1.1n4d187p),
"MPIAB training flights of juvenile greylag geese" (Movebank study 83912796),
by Gatt, Quetting, Cheng and Wikelski (2019). It accompanies the Journal of Avian
Biology paper on dynamic body acceleration during flight ontogeny.

The package is licensed **CC0 1.0**: DSpace `dc.rights` = "CC0 1.0 Universal",
and the README.txt Terms of Use say the same. Please cite the data package.

## Material

Eight hand-raised juvenile greylag geese (*Anser anser*) carried harness-mounted
e-obs "bird battery tags MC-2" while flying behind a microlight aircraft
between July and September 2015. The tags logged back-to-back 1-s
accelerometer bursts: 12 samples per axis at 12.0 Hz, X/Y/Z alternating, which
gives 36 unsigned 12-bit ADC codes (0..4095) per row of `acc.csv`. The result is
an effectively continuous 12 Hz tri-axial log through each 20-150 min
deployment: rest, take-off, flapping flight (wingbeat about 3-4 Hz, close to
the Nyquist limit) and landing.

## Sample = one tag deployment

The reference-data CSV lists 147 deployments, each with a tag, a bird, deploy-on
and deploy-off times, and a deployment-id. Each ACC row is assigned to the
deployment with the same individual and tag whose window contains its
`eobs:start-timestamp`. Within a deployment the bursts are sorted by
start-timestamp and concatenated with X/Y/Z kept interleaved. Codes are written
exactly as published, as little-endian uint16: no calibration, re-signing,
offset removal or Y-axis flip. A single 36-value burst is never a sample.

The following are excluded, and the reasons are recorded in
`filtered/<id>/ingest_stats.json` and the build log:

- the 7 calibration sessions (deployment-id contains "calib"; static bench or
  rotation runs, including the 47-day `Tag3381 Calib` window)
- the 3 `Ultralight` deployments (tag mounted on the microlight aircraft rather
  than on a goose)
- deployments with fewer than 1,000 emitted values (failed tags, such as the
  "Failure (GPS Init Error)" comments) or that are degenerate (a constant axis,
  fewer than 64 distinct codes, or one code holding more than half the values)

Row policy:
- Bursts at other sampling rates are dropped and counted per rate and per
  deployment class; they are not structural failures. The table holds 8,578
  of them, all XYZ with 792 codes (264 per axis): 6,825 at 316.23 Hz,
  1,686 at 100.0 Hz (all from tag 3381, Dec 2015 to Jan 2016) and 67 at
  10.0 Hz. A different rate is a different regime, so only the 413,583
  rows at 12.0 Hz are collected.
- The remaining rows are dropped and counted as structurally invalid if they
  fail any of these checks: axes `XYZ`, frequency `12.0`, exactly 36
  canonical integers in 0..4095, the expected study and sensor type. A
  non-12 Hz row that is not a well-formed burst is also invalid. More than
  1% invalid rows is fatal; the published file has none.
- `visible=false` rows are dropped and counted.
- Rows outside every deployment window are counted.
- Bursts are ordered by (start-timestamp, event-id). The tag sometimes logs
  two distinct consecutive bursts with the same start second: 181 pairs, 179
  of them in kept deployments. Their event-ids are consecutive, with 1-s steps
  on both sides, and event-id order never contradicts start-timestamp order
  within a tag. Both bursts are kept, in event-id order. Byte-identical
  repeats would be kept once; the file has none. A repeated event-id is fatal.

## Scripts

- `download.sh` fetches the DSpace item and bundle JSON (checking license, DOI,
  bitstream uuids, sizes and MD5s), README.txt and reference-data.csv (pinned
  size, MD5 and SHA-256), and acc.csv (188,445,394 B, resumable `curl -C -`,
  published MD5 `351c0e9b3ab652ff5cef2b8afad86bc9`). It then parses acc.csv in
  full. gps.csv is never fetched. Download total is about 188.5 MB.
- `build.sh` runs a synthetic self-test of the parser and selection logic,
  then builds the samples and `index/<id>/samples.jsonl`.
- `verify.sh` re-parses acc.csv with an independent split-based parser,
  re-derives the selection and every sample byte, and checks the index,
  statistics, degeneracy rules and floors.

```bash
bash staging/movebank_greylag_eobs_acc_raw_u16/download.sh
bash staging/movebank_greylag_eobs_acc_raw_u16/build.sh
bash staging/movebank_greylag_eobs_acc_raw_u16/verify.sh
```

## Realized scope

Build of 2026-11-30: **125 samples, 14,727,312 uint16 values, 29,454,624
bytes.**

- Sample size: min 19,944, median 117,468, max 320,292 values per sample. Every
  count is a multiple of 36.
- Coverage: 409,092 bursts from 7 geese and 17 tags, 2015-07-16 to 2015-09-22.
  Every tag id is >= 3381, so one Y-axis convention applies throughout.
  Codes range from 0 to 4024.
- Rows: 422,161 total = 413,583 valid 12 Hz + 8,578 at other rates + 0
  structurally invalid.
  - Of the 12 Hz rows, 4,491 belong to microlight-aircraft deployments.
    None fall in calibration sessions, outside every window, or under
    visible=false, and none are identical duplicates. That leaves 409,092
    emitted bursts.
  - 4,790 of the other-rate rows (316.23 Hz) fall inside kept goose
    deployments, so those deployments have gaps where the tag switched rate.
- Deployments: 147 = 125 emitted + 7 calibration + 3 aircraft + 12 with zero
  12 Hz bursts (tag failures, e.g. "Failure (GPS Init Error)"). None were
  dropped as degenerate.
- Burst steps other than 1 s: 1,812 across all samples. 179 of these are the
  same-second pairs; the rest are tag pauses or other-rate interruptions.
