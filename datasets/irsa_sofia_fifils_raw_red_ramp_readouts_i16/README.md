# irsa_sofia_fifils_raw_red_ramp_readouts_i16

Raw readouts of the red (115-203 µm) Ge:Ga photoconductor array of **FIFI-LS**, the
integral-field far-infrared line spectrometer on SOFIA. They are stored as native **signed
16-bit** integrating-amplifier codes, one sample per raw FITS file, pixel-major.

- Source: NASA/IPAC IRSA, `https://irsa.ipac.caltech.edu/data/SOFIA/FIFI-LS/`
  (anonymous Apache directory tree).
- License: CC0-1.0, under the NASA science-data license for NASA-led missions
  (https://science.data.nasa.gov/about/license). The precedent is the accepted
  `sofia_hawc_plus_raw_sq1_feedback_i32` (see the manifest `[license].notes`).
- Scope: 90 files, one per flight, from 90 flights in 14 observing cycles
  (OC5B..OC9T, 2017-02 to 2022-09). Each file has 400 science pixels × 7,680 readouts,
  which is 6,144,000 bytes per sample and 552,960,000 bytes in total. The download is
  660,101,760 bytes.

## Format and decode

Each raw `_lw.fits` file holds:

- a primary HDU (`NAXIS = 0`, about 20 kB of keywords);
- one BINTABLE, `EXTNAME = 'FIFILS_rawdata'`, with `NAXIS1 = 952` and one row per readout:
  - `HEADER` `8I`, with `TZERO1 = 32768` (housekeeping words). Word 1 is a running
    readout counter, word 4 − 32768 is the readout index inside the ramp (0..31), and
    word 5 − 32768 is the ramp index.
  - `DATA` `468I`, `TDIM2 = '(26,18)'`, with **no TZERO2/TSCAL2**: big-endian
    two's-complement int16. FITS TDIM is Fortran order, so a row is 18 spexel rows of 26
    spaxel columns (`index = spexel*26 + spaxel`).

Which elements of the 18 × 26 frame are science follows the SOFIA Redux pipeline
(`sofia_redux/instruments/fifi_ls/fit_ramps.py`, `resize_data`):

| element | content | kept |
|---|---|---|
| spexel row 0 | "empty pixel" bias reference (the pipeline subtracts it), nearly constant (~−29,300 ± 150) | no |
| spexel rows 1..16 × spaxel cols 0..24 | 16 spectral × 25 spatial science pixels | **yes** |
| spexel row 17 | last spexel, which the pipeline drops (it still shows ramps) | no |
| spaxel col 25 | chopper / grating inductosyn words (0, 99, ~23,800 repeated) | no |

Each sample is laid out as a `[400, n_readouts]` little-endian int16 matrix. Pixel order
is spexel 1..16 (outer) × spaxel 0..24 (inner), and each pixel's readouts are in time
order. A pixel stream is a sawtooth: 32 readouts that climb several hundred codes each,
then a reset.

## Selection (scripts/discover.py)

1. Crawl: 19 cycles, 128 flights, 178,774 raw FITS files, of which 91,654 are `_lw`.
   The crawl is bounded (≤ 8 directory levels per flight, `proc/` and `L4/` skipped).
2. Header-only range reads (bytes 0-31679) of 3,270 `_lw` files: 6 per flight in all
   128 flights, then 30 per flight in the 90 flights of OC5B..OC9T. All of them have
   RAMPLN_R 32, C_SCHEME 2POINT, C_CHOPLN 64, DETCHAN RED, 468I / (26,18), and no TZERO2.
3. Rejected: 216 files from the old cycles OC2C..OC4F, which label the mode
   INSTMODE='2POINT'; OBSTYPE=SKY 252; INSTMODE BRIGHT_OBJECT 66, TOTAL_POWER 133,
   OTF_TP 144, ASYMMETRIC_CHOP 26, SPECTRAL_SCAN 3; NAXIS2 ≠ 7680, 455.
   That leaves 1,975 qualifying candidates in 90 flights, all with CAP_R 1330 pF and
   ZBIAS_R 60 mV. From each flight, the median candidate in URL order is taken.
   The dichroic is 105 µm for 70 of the files and 130 µm for 20.
4. Sizes come from HTTP HEAD. `files.tsv` pins them, and its sha256 column was pinned from the first full download (2026-12-22).

## Probe statistics (4 selected files plus the card's probe file)

- Values range from −30,566 to +24,033, with 13,854-54,007 distinct values per file.
- **Rail share is 0** (no −32768 or 32767), and the most common value is ≤ 0.05% of a file.
- No readout-counter gaps and no constant science pixel.
- Files from 2021-2022 have nearly flat pixels in spaxels 2, 9 and 20 (range < 200 codes,
  probably dead). They are kept as recorded.
- Strict v2 (`zlsim.py gate`) on 4 samples returned STRONG. The nearest family has
  fdist 0.80 (`zenodo_venere_nir_hsi_u16`), and `mast_jwst_nircam_sw_uncal_ramps_u16`
  has fdist 0.84. best_bf is 1.80 (top op `zl.range_pack`), with a production gap of −0.9%.

## Scripts

- `download.sh` fetches the 90 pinned files (curl `-C -`, stall-bounded). It checks the
  size, the sha256 pin, the regime, layout and ramp structure, and scans the headers for
  restrictive notices.
- `build.sh` runs `scripts/fifils_raw.py build`. It writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/verify_fifils.py`, an independent second decoder. It
  byte-compares every sample and checks the statistics, floors and manifest totals.
- `scripts/fifils_raw.py selftest` round-trips a synthetic raw file, including rails, a
  restrictive notice and a corrupted ramp index.
