# COBE DIRBE CIO Band 6 (25 um) Photometry, Float32

This recipe collects the publisher's native float32 Band 6 photometry. The
source is the COBE Diffuse Infrared Background Experiment (DIRBE) Calibrated
Individual Observations (CIO) product, Pass 3B, distributed by NASA LAMBDA.

Each daily CIO FITS file holds one BINTABLE row per 1/8-second observation
made during that day of the cryogenic mission (1989-12-11 to 1990-09-21).
Each row has 109 bytes: pixel number, sub-pixel position, TAI time, next and
previous links, 16 detector photometry columns (`1E`, MJy/sr), and
pointing/flag columns. This recipe emits only column 18, `Phot06` (Band 6,
25 um). One sample is the complete `Phot06` column of one day.

## Scope

- Publisher list: 285 daily files, `DIRBE_CIO_P3B_89345` to `DIRBE_CIO_P3B_90264`
  (15.67 GB). The list comes from LAMBDA's bulk script `dirbe_cio_data_curl.sh`.
- Selection: every 5th file of the sorted list, starting at the first. That
  gives 57 days spread evenly over the mission. Two of those picks are then
  excluded because their Band 6 column holds no valid value at all, so 55 days
  remain. Day 90125 is all sentinels (521,464 x -16378 and 4 x -16383), which
  the first download run's degeneracy check caught on the whole file. For day
  90230, ten 300-row range reads spread across the table were all -16378. Both
  are pinned with their evidence in `excluded.tsv`. No other day is dropped,
  whatever its sentinel share. `selection.tsv` pins file name, day, byte size,
  NAXIS2 and URL. `discover.sh` reproduces it from metadata, minus
  `excluded.tsv`.
- Download: 3,023,904,960 bytes (files of about 38-57 MB). The whole file
  is needed because rows interleave all 16 detectors, so a single column
  cannot be range-projected. The extraction ratio is about 27:1.
- Output: 55 samples, 27,721,209 float32 values, 110,884,836 bytes. Samples
  range from 353,504 to about 522,000 values.

## Order

Samples keep the stored row order. As the FITS header says, rows are "sorted
in order of increasing pixel number", and repeated observations of a pixel
within a day sit in consecutive rows by ascending time. A sample is therefore
a pixel-sorted daily scan: repeated visits of one sky pixel next to its
quad-cube neighbours. It is **not** a time series. The time order could be
rebuilt from `Time` or `Next_obs`, but that would be a local reordering, so
it is not done.

## Values, sentinels, lattice

- Unit: MJy/sr, observed sky brightness (`ZLREMOV = F`, zodiacal light
  included). In the realized build the non-sentinel values have a 1st-99th
  percentile of about 19-100 MJy/sr and a median of about 28-29 MJy/sr. A
  bright tail (1,362 of 27.7 M values are above 700) reaches 5,968 MJy/sr,
  and daily maxima grow over the mission. Rare small negative values (17
  values on 7 days, down to -275.8) are publisher data above the sentinel
  threshold and are kept.
- Sentinels: the header says data replaced by sentinel values have values
  `<= -16375`. The values seen include -16375, -16378, -16380, -16382, -16383
  and -16400. They are kept as stored. Most days have about 2-12%; day 90120
  has 45% and day 90180 is about 37% in a mid-file probe. The index records
  `sentinel_count`/`sentinel_fraction`, stored-dtype `min`/`max` and
  `valid_min`/`valid_max` for every sample.
- Lattice: adjacent distinct values differ by about 0.0134-0.0135 MJy/sr,
  doubled to about 0.027 in some stretches. The step drifts slightly from day
  to day with the calibration. On 9 of the 55 days (90130, 90140, 90150,
  90160, 90170, 90180, 90235, 90245, 90255) two offset lattices interleave
  through the whole day, so those days have about twice as many distinct
  values (about 5,500-6,000 instead of 2,700-3,200). This structure is the publisher's; nothing is
  rescaled or turned into integer codes. No value is integral, the low
  mantissa bytes are fully used, and the values do not sit on one exact
  affine integer lattice even within a window. That makes float32 the honest
  native width (see `representation_notes` in the manifest).

## Why only Band 6

The scout checked the sibling detector columns with Strict v2 features.
Bands 04, 1A, 09 and 10 landed near existing families (fdist 0.07-0.14), and
Band 07 has 9-26% sentinels. Band 6 was the cleanest distinct regime
(nearest fdist about 0.21). The other bands share its calibration-lattice
regime, so emitting them would create sibling clones.

## Rights

COBE is a NASA mission, so this is US Government work. LAMBDA: "There is no
cost involved in the use of LAMBDA; however, if your research benefits from
its use then we request that you include the following acknowledgement".
NASA's images-and-media guidance says NASA content generally is not subject
to US copyright, and that NASA is "committed to transparency, open science,
and making data available to everyone". It also addresses use of NASA
content to train models (the page currently says "SI", super intelligence).
The rights basis and host are the same as for the accepted
`nasa_wmap_healpix_sky_maps_f32`. `download.sh` captures both pages and
content-checks them.

## Scripts

```bash
bash staging/lambda_cobe_dirbe_cio_band6_25um_photometry_f32/download.sh   # ~3.02 GB
bash staging/lambda_cobe_dirbe_cio_band6_25um_photometry_f32/build.sh
bash staging/lambda_cobe_dirbe_cio_band6_25um_photometry_f32/verify.sh
```

- `download.sh` downloads sequentially (the host returns 503 to parallel
  bursts) with resumable `curl -fL -C -`, stall detection and retries. Each
  file is checked for size, FITS schema, NAXIS2 and a non-degenerate Phot06
  column, and the sha256 of every file goes to
  `logs/<id>/source_sha256.txt`.
- `build.sh` extracts Phot06 by byte-plane slicing at the computed data
  offset.
- `verify.sh` runs a synthetic-FITS self-test. It then re-decodes every row
  with a struct built from the 33 `TFORMn` cards, compares every output byte
  and re-checks the sentinel policy, degeneracy, duplicates and manifest
  totals.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/lambda_cobe_dirbe_cio_band6_25um_photometry_f32/`.
