# nsidc_g02180_sheba_declassified_recon_seaice_pan_u8

Declassified ~1 m panchromatic reconnaissance imagery of the drifting SHEBA
(Surface Heat Budget of the Arctic Ocean) ice camp, from NOAA@NSIDC data set
G02180 "SHEBA Reconnaissance Imagery, Version 1" (Fetterer & Untersteiner
2000, doi:10.7265/N50V89RX). One sample = one 5 km x 5 km image subset of one
acquisition date, emitted whole as its stored 8-bit grey levels.

## Source

- Landing page: https://nsidc.org/data/g02180/versions/1
- User guide: https://nsidc.org/sites/default/files/g02180-v001-userguide_0.pdf
- Files: `https://noaadata.apps.nsidc.org/NOAA/G02180/subset/<date>/<date>_subset.tif`
  (37 files, 15.3-25.6 MB, 858,428,478 bytes in total). The 57-image `hires/`
  products (~345 MB gz each) are not used. 20 of the 57 dates (e.g. 98sep28,
  98oct03) have no subset.
- The imagery was acquired for the Medea Environmental Intelligence and
  Applications Program and released by the National Imagery and Mapping Agency
  at NSF's request. NSIDC requires a citation and states no other restriction.
  No explicit licence text exists; the public-domain basis is U.S. Government
  origin plus the declassified public release (see `manifest.toml` `[license]`).

## Format facts (probed 2026-12-24 with range GETs on every file)

- Classic TIFF, big-endian (`MM\0*`), ERDAS IMAGINE writer, with a single IFD
  placed after the pixel data (next IFD = 0). GeoTIFF tags (ModelPixelScale,
  ModelTiepoint, GeoKeys; polar stereographic) are present.
- 8-bit, 1 sample, uncompressed, MinIsBlack, PlanarConfig 1.
- **34 files are tiled** (64x64 tiles, edge tiles padded to 4096 bytes).
  **3 are stripped**: 97aug25 (13 rows/strip), 98jun24 (13 rows/strip, last
  strip padded to a full 13 rows) and 98jun25 (14 rows/strip). The card's
  "strips only" description was wrong; the decoder handles both.
- Raster sizes 3870x3870 .. 5002x5002. The pixel size is 1.0000-1.2925 m and
  matches the native pixel size in user guide Table A-1, so each subset is
  about 5 km square at native resolution.
- MinSampleValue/MaxSampleValue tags show a per-date linear stretch (for
  example 1..255, 17..255, or 2..133 for 98sep04), so the occupied code
  lattice differs between dates.
- Corner tiles of some subsets (e.g. 97aug28, 98jun22) are all 0. These are
  off-swath pixels of the rotated image (user guide Figure 2). They are kept as
  stored.

`selection.tsv` pins date, file name, size, width, height, layout and IFD
offset for every file. The archive publishes no checksums. `download.sh`
writes `downloads/<id>/sha256.tsv` on first download, and build/verify refuse
files that disagree with it.

## Scripts

- `download.sh`: runs the parser self-test, then a 4-byte liveness GET. It
  fetches resumable `.part` files with curl (`-C -`, `--speed-limit 1024
  --speed-time 120`, no `--max-time`, 4 parallel transfers, up to 6 passes).
  Each file then has its size checked, its IFD validated and pinned, and is
  fully decoded before it is accepted. Ends by writing the sha256 ledger.
- `build.sh`: decodes each file (block-major scatter) and applies the fill
  rule (drop a file whose top code is at least 80% of its pixels). It writes
  `samples/<id>/sheba_recon_pan_grey_u8/<YYYY-MM-DD>_<date>_<W>x<H>.u8`,
  `index/<id>/samples.jsonl` (with per-file fractions at 0/254/255, top code
  and share, distinct codes, entropy, the tag min/max, and pixel scale and
  tiepoint as auxiliary metadata) and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: re-decodes each file with an independent row-major assembler
  and compares sha256 against the sample. It re-applies the drop rule,
  recomputes histogram-derived index fields, and rejects degenerate images
  (< 32 distinct codes) and duplicate images. It also checks floors, the 1 GB
  cap and the manifest counts.
- `scripts/g02180.py`: pure-stdlib implementation (`selftest`, `plan`,
  `check-downloads`, `build`, `verify`).

## Homogeneity and scope

One product (NSIDC subset GeoTIFF), one sensor class, one site (the SHEBA
drifting camp, 74.8-80.4 N, 141-168 W) and one release/subsetting process.
The per-date contrast stretch is like per-frame AGC: same semantics, different
gain. Dates are not split into families. Season varies from autumn freeze-up
(1997) through dry snow (May 1998) and melt ponds (June-August) to freeze-up
(September 1998). This is natural content variation.

Expected output if nothing is dropped: 37 samples and 844,074,183 values.

## Realized build (2026-12-24)

- Download 858,441,672 bytes (37 TIFFs plus the sha256 ledger). Build emitted
  37 samples, dropped none, 844,074,183 values. Median 23,687,689 values per
  image, range 14,976,900 (98may20, 3870x3870) to 25,020,004 (5002x5002).
  verify re-decoded every image and all are byte-identical.
- Fill and saturation: no file reaches the 80% mode-share drop rule. The
  largest single-code shares are 98may07 (254 at 41.5%, plus 0 at 11.9%),
  98jun06 (255 at 29.3%, 0 at 27.4%), 98aug30 (0 at 25.8%), 98jun09 (0 at
  23.1%) and 98jun04 (255 at 16.6%, 0 at 13.7%). In all of them the 0 pixels
  are off-swath corners and the 254/255 pixels are saturated bright snow.
- Per-date stretch: distinct codes per image range from 39 (98sep09) to 256.
  Order-0 entropy ranges from 3.79 to 7.47 bits. 98sep04 occupies 0..151.
- Strict v2 (`tools/autocollect/strict_v2.py gate`): verdict OK, best_bf
  1.392 (top op tokenize_numeric_sorted), gap -3.13%, mode share 0.234.
  The nearest families are au930 digisonde amplitude (fdist 0.354) and SBF-SEM
  BSE slices (0.373, d_bf 0.126). The imagery neighbours G10022 POES film,
  Landsat MSS, HiRISE, CTX and NAIP tree height are all in the library and
  are farther than fdist 0.41.
