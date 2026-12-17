# ESO HARPS raw tungsten-lamp echelle flat frames (uint16)

24 complete raw calibration exposures of HARPS, the fibre-fed cross-dispersed echelle
spectrograph on the ESO 3.6m telescope at La Silla. In each exposure the calibration unit
feeds the tungsten-halogen lamp into both fibres: `DPR.TYPE = LAMP,LAMP,TUN`, template
`HARPS_ech_cal_tunAB`, HAM mode, 25 s. There is one frame per even-month 15th from 2018-04
to 2022-10. Each sample is the whole 2-chip EEV 2k4k mosaic as archived: chip 1 then chip 2,
each 4096 rows x 2148 columns (50 prescan + 2048 active + 50 overscan), stored as native
uint16 ADU (FITS `BITPIX 16` + `BZERO 32768`) and written little-endian.

- Source: ESO Science Archive Facility, `https://dataportal.eso.org/dataportal_new/file/<dp_id>`
  (`<dp_id>.fits.Z`, Unix compress). Selection is made with the ESO TAP service
  (`https://archive.eso.org/tap_obs/sync`, table `dbo.raw`).
- License: CC BY 4.0. The ESO data access policy
  (https://archive.eso.org/cms/eso-data-access-policy.html) says: "All data in the ESO
  archive retain ESO's copyright, and are distributed according to the terms of the Creative
  Commons Attribution 4.0 International license (CC BY 4.0)". It also says raw and processed
  files "may be distributed by third parties ... Credit to the ESO provenance of the data
  must be acknowledged, and the file headers preserved", and "All calibration data are public
  immediately after the observations." `download.sh` re-checks these sentences.
  Attribution text is in the manifest `citation`: ESO programme 60.A-9036(A), the HARPS
  calibration plan. The samples are decoded pixel arrays. The original files and their
  headers stay at ESO under the dp_ids, which the index records.
- Scope: 24 frames from 5 calendar years (2018-2022), 422,309,984 values and 844,627,968
  primary bytes. The download is 584,125,266 bytes of `.fits.Z` plus a 30 KB policy page.

## What the values are

HARPS disperses light from two fibres (A and B) with an echelle grating and a cross-disperser,
and images about 70 orders (roughly 380-690 nm) onto a mosaic of two EEV 2k x 4k CCDs with
15 um pixels (`DET CHIPn PSZX/PSZY = 15.0`). The mosaic is read by a FIERA controller at 416 kHz (normal mode, gain
about 0.75 ADU/e-, RON 6-7 e-).

In a tungsten flat, each order appears as a pair of bright, smooth fibre traces (A and B).
Along the dispersion they follow the blaze function. Across orders they follow the spectral
energy distribution of the lamp. Between the order pairs there is a floor of bias plus
scattered light. Every row also carries 50 prescan and 50 overscan bias columns.

The two chips have different bias levels and different flux, because the lamp is much
fainter at one end of the spectral range. Measured on the two probe frames:

| frame | chip | bias (pre/overscan median) | median | p90 | p99 | max |
|---|---|---|---|---|---|---|
| 2018-04-15 | 1 | 250 | 366 | 10,577 | 31,088 | 65,535 (4 px) |
| 2018-04-15 | 2 | 179 | 215 | 3,528 | 14,213 | 26,750 |
| 2022-10-15 | 1 | 250 | 312 | 5,315 | 16,965 | 65,535 (2 px) |
| 2022-10-15 | 2 | 176 | 195 | 1,816 | 6,548 | 9,907 |

Both chips are the same kind of signal: a floor of bias plus read noise, with smooth order
profiles on top. They differ only in level. They are the two physical halves of one detector
readout in one natural file, not symmetric clones, so they stay together in one sample in
file order. The table also shows the slow decline in lamp flux between 2018 and 2022 (lamp
ageing). `build.sh` writes per-chip median, p90, p99, bias, min, max, distinct values and the
dominant-value share for every frame to the index and to `filtered/<id>/ingest_stats.json`.

Realized over all 24 built frames (2026-12-16 build):

| chip | bias (pre/overscan median) | image median | p99 | max |
|---|---|---|---|---|
| 1 | 248-259 | 312-366 | 16,965-31,088 | 65,535 (a few px per frame) |
| 2 | 176-185 | 195-215 | 6,548-14,213 | 9,907-26,750 |

The global minimum is 158 ADU. Chip 1 p99 drops steadily from 2018 to 2022 (lamp ageing).
2021-02-15 and 2021-12-15 have biases a few ADU higher (259/185 and 255/184); their headers
pass the same regime.

## Regime and selection

`discover.sh` runs this query on `dbo.raw`:

```
instrument='HARPS' and dp_type='LAMP,LAMP,TUN' and tpl_id='HARPS_ech_cal_tunAB'
and exposure between 24.99 and 25.0 and date_obs between '2018-01-01' and '2022-12-31'
```

On 2026-12-16 it returned 9,009 rows (2018-04-05 to 2022-12-13). The selection rule is in
`scripts/discover_select.py`. For each even-month 15th, it takes the first row with
`tpl_expno = 1` (the first exposure of a flat sequence) and `ins_mode = HARPS`, dated on or
after the 15th and within the same month. Targets without such a row are skipped, not filled
from another month. Five were skipped: 2020-04, 2020-06 and 2020-08 (La Silla COVID-19
shutdown, with no data from 2020-04 to 2020-09), 2021-04 (no flats that month), and 2022-12
(the last sequence in the result is on the 13th). That leaves 24 of 29 targets: 5 in 2018,
6 in 2019, 3 in 2020, 5 in 2021 and 5 in 2022. One pin, 2020-10-17, is the first sequence
after the shutdown. Its headers pass the same regime, and its realized statistics are in
family (chip 1 median 332, p99 22,490; chip 2 median 203, p99 8,206).

Each frame was checked at pin time on a 128 KiB range prefix (primary header and first
extension header). Download, build and verify then check the whole file:

- primary: `NAXIS 0`, `INSTRUME HARPS`, `TELESCOP ESO-3P6`,
  `DPR CATG/TECH/TYPE = CALIB/ECHELLE/LAMP,LAMP,TUN`, `TPL ID HARPS_ech_cal_tunAB`,
  `INS MODE HARPS`, `INS LAMP6 = HALO` on, `DET CHIPS 2`, `DET OUTPUTS 2`,
  `DET READ SPEED '416kHz,1,high'`, `READ MODE normal`, `READ CLOCK 416kpx/rr`,
  `WIN1 BINX = BINY = 1`, `WIN1 NX 4296`, `NY 4096`, `NDIT 1`, `EXPTIME` 24.99-25.0 s;
- exactly two `IMAGE` extensions, `BITPIX 16`, 2148 x 4096, `BZERO 32768`, `BSCALE 1`,
  `EXTNAME CCD-44` (both chips carry this name), `DET CHIP<n> INDEX = n` in file order,
  `OUT1 PRSCX = OVSCX = 50`, zero padding and no trailing bytes.

A header diff of the 2018 and 2022 probes found no regime-relevant change. The differences
were readout and shutter timings, the ADC slide position (telescope path, not used by
calibration light), CCD temperature setpoints at the 1 K level, and LFC bookkeeping
keywords.

## Conversion

The `.Z` stream is decoded to the FITS file. Each 2880-byte header is parsed to `END`. For
extension 1 and then extension 2, the script reads 2148 x 4096 big-endian int16 values, adds
`BZERO = 32768` (equivalently, flips bit 15) and writes little-endian uint16 in FITS order
(column fastest). There is no bias subtraction, trimming, flat normalisation or masking.

Decoders:

- `download.sh` validates each file through `gzip -dc` (gzip reads compress(1) `.Z`) and
  records the decompressed size and SHA-256.
- `build.py` decodes with `scripts/unlzw.py`, a pure-stdlib LZW decoder (about 3 s per frame),
  and requires that the result equals the gzip decode.
- `verify.py` decodes with `gzip -dc` again, parses the headers with its own card reader,
  decodes each chip by a big-integer sign-bit XOR plus array byteswap, cross-checks every
  97th row with struct arithmetic, and byte-compares every sample.

`scripts/selftest.py` tests the LZW codec against `gzip -dc` on synthetic streams (KwKwK,
CLEAR codes, code-width growth, maxbits 12 and 16). It also runs the FITS reader on a
synthetic 3-HDU file, checks that 8 off-regime mutations are rejected, and tests the BZERO
conversion.

## Scripts

- `discover.sh`: re-derives `sources.tsv` (TAP query, selection, prefix probes). Not run by
  `download.sh`.
- `download.sh`: checks the license page, then fetches each frame sequentially with resumable
  curl (`-C -`, retries, `--speed-limit 1024 --speed-time 120`, no `--max-time`). It then
  checks size, compressed-prefix SHA-256, `gzip -t`, the full header and layout regime, and
  the primary-header SHA-256 pin, and writes `download_plan.tsv` with the full SHA-256 values.
- `build.sh`: runs `scripts/selftest.py`, then `scripts/build.py`.
- `verify.sh`: runs `scripts/verify.py`.

## Caveats

- These are calibration frames, not science exposures. They are still genuine measured
  detector intensities of a ground-based echelle spectrograph, and they form the most
  homogeneous raw HARPS population (thousands of identical-recipe frames).
- Lamp flux declines slowly over 2018-2022. Bias level, unit, lattice and readout regime do
  not change.
- A few pixels per frame read 65535 (hot pixels or cosmic-ray saturation). They are kept.
  Build fails if more than 0.1% of a chip is at 65535.
- The archive publishes no checksums. Each file is pinned by size, the SHA-256 of its first
  128 KiB and the SHA-256 of its primary header. Full hashes are recorded at download time.
- About 35 MB per sample. Samples are whole natural files and are not tiled.
