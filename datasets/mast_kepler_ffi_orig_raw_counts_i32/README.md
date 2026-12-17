# Kepler prime-mission ffi-orig: raw co-added CCD channel images (int32)

The Kepler photometer read out a full-frame image (FFI) of all 84 CCD
outputs about once a month during the prime mission (2009-2013). Each
`*_ffi-orig.fits` file at MAST holds 84 IMAGE extensions
(`EXTNAME='CHANNEL'`), one per CCD output. Each is a 1070 x 1132 `BITPIX=32`
array of raw counts summed onboard over `NUM_FRM = 270` frames of 6.02 s
(about 29.4 min). The values come before any black-level, smear, gain,
linearity or flat-field calibration. FFIs are also not requantized or
Huffman-coded (`COMPTABL = -1`, `REQNFILE = 'None'`), unlike Kepler/TESS
cadence pixel data. Every image includes the collateral pixels: leading and
trailing black columns, masked-smear rows and virtual-smear rows.

This recipe emits a selection of these channel images exactly as stored,
converting only FITS big-endian to little-endian.

## Scope

- Source: `https://archive.stsci.edu/missions/kepler/ffi/`. The listing has
  155 `ffi-orig`, 53 `ffi-cal` and 53 `ffi-uncert` files. Only `ffi-orig`
  files with an `ffi-cal` counterpart are candidates: these are the 53 science
  FFIs from quarters 0-16. The 102 unpaired `ffi-orig` files are commissioning
  (2009 days 069-113) and post-prime engineering frames (late 2013), and they
  are excluded. Calibrated (`ffi-cal`, float) and uncertainty files are never
  used, and neither are K2 FFIs.
- Files: one FFI per quarter for quarters 2, 4, 5, 7, 10, 12, 13 and 15. That
  is two per spacecraft season, from 2009-08-19 to 2012-12-06. Within each
  quarter the middle FFI in timestamp order is taken.
- Channels: one per sky group, 84 in all (10-11 per FFI). Kepler rolls 90°
  each season, and its focal plane is 4-fold symmetric. Each patch of sky
  (`SKYGROUP`, 1-84) therefore lands on a different CCD channel each season,
  but in the same pixel orientation. Two views of a sky group from any two
  quarters are near pixel-aligned re-exposures:
  - in the same season, it is the same channel, and the science region
    correlates at r ≈ 0.99;
  - across seasons, the header WCS has the same CD-matrix signs and puts the
    reference points within 4-7 px of each other.

  An earlier 96-sample selection repeated 12 sky groups across seasons. Most
  of those pairs gave unclipped r ≈ 0.01 only because of the few-pixel
  offset. Sky group 11 (Q5 ch15 vs Q12 ch11, offset purely along rows) gave
  r = 0.68: its saturated bleed columns were aligned. So each sky group is
  now used exactly once. The rule (`kffi.py select_channels`, deterministic):
  sky group *g* goes to FFI `(g-1) mod 8` (FFIs in quarter order). It moves to
  the next FFI cyclically when *g* sits on module 3 (channels 5-8, failed
  January 2010) in that FFI's season, or when that FFI already holds 11
  channels. The realized result:
  - 84 samples, all 84 sky groups, each once
  - 84 distinct (season, channel) pairs, 10 or 11 per FFI
  - module 3 never used
  - the closest pair of samples has WCS reference points 1.23° apart, while
    one output channel spans about 1.2° x 1.1°

  The per-season channel → `SKYGROUP` map was read from all 84 channel
  headers of each of the 8 files, and it is identical within a season.
  `selection.tsv` records the `skygroup` per row. `download.sh` and
  `verify.sh` both check it against the fetched header.
- **84 samples**. Each sample is 1,211,240 int32 values (4,844,960 bytes),
  for **406,976,640 bytes** of primary output.
- The download uses HTTP byte ranges, not whole files. Each piece is the
  channel's 4-block header plus its data, 4,856,480 bytes. There are also 8
  primary headers of 17,280 bytes each and the license page. The total is
  about 408.2 MB.
- `discover.sh` re-derives `selection.tsv` and diffs it against the committed
  file. It uses only metadata requests:
  - the listing
  - 17,280-byte primary-header probes of the 53 science FFIs, to pick the
    files
  - 11,520-byte channel-header probes of all 84 channels of the 8 picked
    files (672 probes, about 7.7 MB), to read `SKYGROUP`

  `download.sh` deletes channel pieces left over from an earlier selection
  before it fetches.

## Layout and offsets

All 53 science FFIs have the same layout. The primary header (`NAXIS=0`)
takes 6 blocks (17,280 bytes). Each channel then takes a 4-block header
(11,520 bytes) and 1683 data blocks (4,844,960 data bytes padded to
4,847,040). The file size is 17,280 + 84 x 4,858,560 = 408,136,320 bytes.
Channel *c* starts at `17280 + (c-1)*4858560`. `download.sh` confirms the
file size from `Content-Range`. It then parses every fetched header and
requires `XTENSION='IMAGE'`, `BITPIX=32`, `NAXIS1=1132`, `NAXIS2=1070`,
`EXTNAME='CHANNEL'`, the expected `CHANNEL`/`MODULE`/`OUTPUT`, `NUM_FRM=270`
the `SKYGROUP` pinned in `selection.tsv`, and no `BZERO`/`BSCALE`/`BLANK`. Primary headers must have
`DATATYPE='ffi'`, `NUM_FFI=270`, `NEXTEND=84`, `TELESCOP='Kepler'`,
`OBSMODE='full frame image'` and the pinned `QUARTER`. The SHA-256 of each
piece goes into `downloads/<id>/download_inventory.tsv`. Build and verify
check pieces against it.

## Sample

`samples/<id>/kepler_ffi_orig_raw_counts_i32/<stem>_q<QQ>_ch<CC>.bin` holds a
little-endian int32 image `[1070 rows, 1132 columns]` in stored FITS order
(column index fastest). The natural record is one CCD-channel HDU. The
module, output, channel, skygroup, quarter, season and observation date are
metadata in `samples.jsonl` only.

## Values and width use

The probes of 2026-12-16 (Q15, channel 43; rows 5, 500 and 1060) show what
to expect:

- black/pedestal near 1.84e5-1.92e5
- sky near 1.95e5
- stars up to more than 1e6

Rows 1059-1062 (0-based, in the virtual-smear block) are bright in every
image, not just in one channel. Their median over the science columns was
1.54e6-1.77e6 in all 96 images of the first build (and in the
current 84). The rows around them sit
near 1.9e5-2.0e5.

A whole Q2 channel-84 piece probed on 2026-12-16 gave min 185,750, max
3,483,248 and 36,570 distinct values. Values therefore occupy about 22 bits.
The third byte is always in use (pedestal > 2^17). The top byte is expected
to be zero or almost so, because the co-added saturation level is a few
million DN, below 2^24. This is the honest native width: FITS stores the
data as int32, and the values overflow 16 bits by a factor of 3-50. `verify.sh`
prints, per sample, the min, median, max, distinct-value count and fraction
of values ≥ 2^24. It also prints the global maximum and the overall count
of values ≥ 2^24 to document width use.

The `BUNIT` header card reads `'electrons/s'`. That card comes from a
template shared with the calibrated products. The `ffi-orig` values are raw
DN sums.

## Missing values and checks

The channel images have no `BLANK` and no fill values. Every word is kept.
These conditions are fatal in any image:

- a negative value
- more than 1% zeros
- fewer than 1000 distinct values
- a maximum below 2^17

`verify.sh` (`scripts/verify_kffi.py`) does not import the build code. It
re-parses each header with its own card reader and decodes row by row with
`struct`. It compares every sample byte for byte and re-checks index
fields, statistics, inventory hashes, duplicate samples, the ≥80%
single-value fill limit and the manifest totals. It also checks that the
samples are independent:
- it fails on any module-3 channel;
- it re-reads `SKYGROUP` from every channel header, compares it with
  `selection.tsv` and the index, and fails unless all 84 sky groups appear
  exactly once;
- it reads `CRVAL1`/`CRVAL2` from every header and fails if any two samples'
  WCS reference points are less than 0.5° apart on the sky. The old repeated
  pairs were 0.006° apart;
- it fails if the download inventory does not list exactly the selected
  pieces;
- it prints the sky-group count and the minimum pairwise separation.

## Novelty

The only local Kepler family is `mast_kepler_fgs_guide_star_centroid_f64`
(64-bit centroids, a different quantity). The nearest 32-bit relative is
`mast_tess_spoc_tpf_raw_cnts_i32`: TESS 11x11 target stamps over time,
requantized onto a sqrt ladder. This recipe instead has full spatial CCD
readouts from a different instrument: not requantized, with collateral
regions, smear and unremoved cosmic rays. Byte-level closeness to the TESS
family is the main risk, and the Strict v2 gate decides it.

## License

NASA science data are CC0: "Unless the data file is marked with a
restrictive notice or license, data that is provided from a NASA-led
mission including observations, engineering, calibration, and auxiliary
data are licensed as Creative Commons Zero. There are no restrictions on
the usage of these data." (<https://science.data.nasa.gov/about/license>).
`download.sh` refetches the page and requires these phrases.

## Running

```
bash staging/mast_kepler_ffi_orig_raw_counts_i32/download.sh   # ~408.2 MB, resumable
bash staging/mast_kepler_ffi_orig_raw_counts_i32/build.sh
bash staging/mast_kepler_ffi_orig_raw_counts_i32/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/mast_kepler_ffi_orig_raw_counts_i32/`.
