# heasarc_swift_bat_survey_dph_counts_u8

Swift BAT survey-mode **detector plane histograms** (DPH) are the onboard
8-bit photon-count histograms of the Burst Alert Telescope's coded-mask
CdZnTe detector plane. For each survey snapshot (one row of the `BAT_DPH`
table), every cell of the 286 x 173 detector grid carries an 80-channel
pulse-height spectrum covering about 14–195 keV. The grid holds 32,768 real
detectors; the module/sandwich gap cells are always 0. Each kept row becomes
one uint8 sample of channels 1..78: 173 x 286 x 78 = **3,859,284 values**, in
stored order with DETY slowest and channel fastest.

- Source: HEASARC Swift archive,
  `https://heasarc.gsfc.nasa.gov/FTP/swift/data/obs/<YYYY_MM>/<obsid>/bat/survey/sw<obsid>bsvpbo*.dph.gz`
- License: CC0-1.0, under the NASA SMD data license for NASA-led missions
  (<https://science.data.nasa.gov/about/license>). `download.sh` fetches that
  page on every run and checks it.
- Scope: 30 pinned files, one per month bucket evenly spaced over
  2005_01..2025_12 (`round(i*251/29)`), 42,022,819 gzip bytes, 63 snapshot
  rows. Realized output (build 2026-12-23): 62 samples, 239,275,608 bytes;
  one row dropped (sw00083534005 row 2, a 7 s truncated snapshot, 99.1%
  zeros, `short_exposure_lt_20s`).

## Why uint8, and why channels 0 and 79 are dropped

`DPH_COUNTS` is declared FITS `3958240I` (int16), but the bins are onboard
8-bit counters. The rejected 16-bit attempt
(`heasarc_swift_bat_survey_dph_counts_i16`) found no value above 255 in about
20 rows from 2005 to 2020, and the top of the distribution was flat rather
than clipped. Here the int16 values are narrowed losslessly to uint8, and the
build fails on any value outside 0..255. The only exception is the declared
TNULL (-32768): a row containing it is dropped as missing telemetry.

Channel 0 (underflow) and channel 79 (overflow) collect everything outside
the band. Their counters reach 255 routinely and wrap modulo 256; probe rows
show edge maxima of 196–255, while the in-band maxima are 20–228 and sit as
isolated singletons. Both edge channels are removed.

## Row policy (build.py and verify.sh, applied independently)

| condition | action |
|---|---|
| value outside 0..255 that is not TNULL | fatal |
| any TNULL in the row | drop row (`null_values`) |
| `DATA_FLAGS != 0` | drop row |
| `EXPOSURE <= 0` | drop row |
| `EXPOSURE < 20 s` | drop row (`short_exposure_lt_20s`): truncated snapshot fragment, nearly all-zero plane |
| any kept channel 1..78 value >= 250 | drop row: possible in-band wrap |

The decision for every row is written to
`filtered/<id>/row_decisions.tsv`. Structural zeros stay in place; nothing is
sparsified. Zero fractions run about 0.55–0.95, depending on exposure and
background.

## Selection (discover.sh, run 2026-12-23)

For each month bucket, the sorted obsid list is entered at its middle. A
window of 40 obsids is listed, and only `bsvpbo` files (pointed survey, listed
size up to 6 MiB) are candidates. The candidates are ranked by closeness to
the window's median listed size, which picks a representative file rather
than the brightest. The first file whose `BAT_DPH` header passes the regime
pins is selected:

- Survey_80, LDPEBINS 80, POINTING
- TDIM3 (80,286,173), TNULL3 -32768
- the exact 11-column layout, NAXIS1 7916758
- 1..8 rows

All 30 buckets selected their first candidate. `sources.tsv` pins the URL,
size, ETag, Last-Modified, NAXIS2, data offset, DATE-OBS, OBJECT, PROCVER and
the BAT_DPH CHECKSUM/DATASUM. `download.sh` records the SHA-256 of each file,
and build and verify enforce it.

The targets are whatever Swift was pointing at in the window. They include
7 `saa-cold-*` fields, Galactic survey tiles, AGN, X-ray binaries, SMC
transients, and two 2005 engineering pointings (`saf_cir_chk1` and
`Non-Science Data`). The DPH quantity is the same for all of them: a
Survey_80 histogram of the whole detector plane accumulated over the
snapshot.

## Files

- `discover.sh` / `scripts/discover.py`: resolve the selection (curl only).
  Writes `sources.tsv`, `discovery_outcomes.tsv` and `discover.log`.
- `download.sh`: fetches the 30 pinned files and the license page.
  `scripts/check_payload.py` then checks each file semantically: gzip CRC,
  regime, pins, recomputed DATASUM and value range.
- `build.sh`: runs `scripts/selftest.py` (a synthetic FITS round trip), then
  `scripts/build.py`.
- `verify.sh`: an independent decoder with its own DATASUM, TFORM walk and
  row policy. It requires byte equality with the stored samples and agreement
  with the index, the decision table and the manifest totals.
- `scripts/bat_fits.py`: the shared FITS helpers.

## Known limits

- Rows with short exposures (55–110 s, in 2016–2025 1-row files) are about
  95% zeros. They are kept because they are genuine snapshots.
- The wrap guard (>= 250) is a heuristic. A bin that wrapped while every
  other in-band value stayed below 250 would not be detected. On the probe
  rows the in-band upper tail is sparse and far below the ceiling.
- Energy calibration per channel changes slowly with the onboard gain and
  offset tables (GAIN_INDEX and OFFSET_INDEX are recorded in the index). The
  80-channel layout itself does not change.
