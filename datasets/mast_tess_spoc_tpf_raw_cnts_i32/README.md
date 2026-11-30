# TESS SPOC 2-min Target Pixel Files: RAW_CNTS (int32)

Raw, uncalibrated pixel counts from NASA TESS target pixel files (TPFs).
For each 2-minute cadence the spacecraft co-adds 2-s CCD frames onboard,
with cosmic-ray mitigation. The `RAW_CNTS` column holds those sums for an
11x11 pixel stamp around the target, before any bias, smear, flat-field or
gain calibration. Values run from 210,060 to 1,313,689 counts (most pixels 2.1e5–3e5): the
co-added bias pedestal plus the star's PSF and the sky background. The upper
byte is almost constant because of that pedestal. That is expected and
nothing is rescaled.

**Requantized levels.** The spacecraft requantizes pixel values before
downlink for compression. The table is square-root-like, matched to shot
noise. Stored values therefore fall on a discrete ladder whose spacing
grows with level: 8–10 counts near the pedestal, about 100 near 3e5, about
380 near 1.2e6. A faint-star file realizes only 345–500 distinct values
across 2.38 M words. Brighter stamps realize up to 2,803. The 24 files
together use 4,080 levels. This is how the instrument records data, and it
is preserved: values are copied exactly, not mapped to level indices.

## Scope

- Sector 40 only (2021-06-25 to 2021-07-23), SPOC `spoc-5.0.40`, 2-min
  products (`*-s_tp.fits`). No 20-s fast-cadence TPFs, no FFI cutouts.
- 24 targets, all with the standard 11x11 stamp (`TFORM 121J`,
  `TDIM (11,11)`). Bright-star TPFs with larger stamps are excluded so the
  family has one geometry.
- `discover.sh` resolves the selection deterministically: it parses the
  official MAST bulk script, takes a TIC-ordered stride sample of 40, probes
  each file with HEAD and a 40 KB header range, keeps the 35 with 11x11
  stamps, and spreads 24 picks across them. The result is pinned in
  `selection.tsv`: filename, size, MD5 (S3 ETag), camera/CCD, Tmag, and
  table geometry. All 4 cameras appear; Tmag runs from 8.3 to 16.8.
- Download is 1,194,117,120 bytes (24 x 49,754,880). Realized primary
  output: 24 samples of 19,643 cadences x 121 = 2,376,803 int32 values
  (9,507,212 bytes) each. That is 228,173,088 bytes in total, about 19% of
  the download. There is no source-side column projection.

## Sample

One sample per TPF:
`samples/<id>/tess_tpf_raw_cnts_i32/tic_<16-digit TIC>_s0040_raw_cnts.bin`.
It is a little-endian int32 cube `[valid_cadence, 11, 11]`, with the stamp in
stored FITS order (column index fastest). The whole target-sector
observation is the natural record. A single 121-value cadence is not.

## Missing values and quality

- In sector 40 there is one mid-sector downlink gap: rows 9,901–10,566 of
  20,309, 666 contiguous cadences, identical in all 24 files. There
  `RAW_CNTS` is `TNULL = -1` in every pixel, `TIME` is NaN, and `QUALITY` is
  8. These fill rows are dropped, 3.28% of source rows. Rows with only some
  null or negative pixels would also be dropped and counted separately.
  None occurred.
- Rows with other nonzero `QUALITY` flags but real counts are kept. These
  include momentum dumps, coarse pointing and scattered light. Raw counts
  are genuine detector output either way. Their number is recorded per
  sample as `flagged_kept_rows`: 32–38 per file (momentum dumps with flag
  32, manual exclusions with 128, and their combinations), except TIC
  229513498, which also has 966 rows flagged 4096 (scattered light). The
  total is 1,755 of 471,432 kept rows.
- A file with more than 20% dropped rows fails the build.

## Scripts

- `download.sh`: fetches the NASA license page and checks for the CC0
  phrases. Then, for each selected TPF, it does a resumable curl download
  from the MAST endpoint (which redirects to the public `stpubdata` S3
  bucket), checks size, MD5 and FITS magic, and validates the schema with
  `scripts/tpf.py check`. SHA-256 goes into `download_inventory.tsv`.
- `build.sh`: `scripts/tpf.py build`. It derives column offsets from the
  header TFORMs, drops fill rows, byte-swaps with `array`, and writes the
  index and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `scripts/tpf.py verify`. It re-decodes every row
  independently with `struct`, compares the sample bytes, the index fields
  and the stats, and rejects stale files and degenerate or hollow samples.

## License

NASA science data license (https://science.data.nasa.gov/about/license):
data from NASA-led missions "are licensed as Creative Commons Zero. There are
no restrictions on the usage of these data", unless a file carries a
restrictive notice. TPF headers carry none.

## Novelty

The only TESS family in the corpus is `nasa_tess_lightcurves_f32`: calibrated,
detrended 1-D PDCSAP flux from separate `*_lc.fits` products. This recipe
takes different files (`*_tp.fits`) and a different quantity: uncalibrated
integer counts in a 2-D stamp per cadence.
