# LRO Mini-RF X-band baseline Level-1 CDR strips (hybrid-polarity cross-products, float32)

Lunar SAR imagery from the Mini-RF radar on NASA's Lunar Reconnaissance Orbiter.
Mini-RF transmits left-circular polarization and receives linear H and V; the
Level-1 Calibrated Data Record (CDR) stores, per 75 m ground-range pixel, the
four Stokes building blocks |H|^2, |V|^2, Re(HV*) and Im(HV*) as a headerless
4-band PC_REAL (little-endian IEEE float32) raster, sample-interleaved
(16 bytes per pixel).

- Data set: `LRO-L-MRFLRO-4-CDR-V1.0`, NASA PDS Geosciences Node,
  <https://pds-geosciences.wustl.edu/lro/lro-l-mrflro-4-cdr-v1/>
- Products: `lxb_<orbit>_1cd_xiu_<lat><lon>_v1.{img,lbl}` (X-band 7140 MHz,
  `INSTRUMENT_MODE_ID = "BASELINE_X"`), detached PDS3 labels
- License: NASA SMD open scientific data policy (`LicenseRef-NASA-SMD-Open-Data`),
  same basis as the accepted same-host Diviner and LOLA recipes

## Scope and selection (`discover.sh` → `sources.tsv`)

1. The five volume MD5 lists list 953 X-band baseline Level-1 strips
   (`lxb_*_1cd_xiu`). Excluded: S-band baseline `lsb_` (other frequency, 90
   strips), zoom modes `lsz_`/`lxz_` (`xku`, other resolution; S-band zoom strips
   reach 2.3 GB), and the 6 rare `xgu/xhu/xju` products.
2. `errata.txt`: "Since 26 December 2010, the Mini-RF instrument has not
   transmitted the RF energy required to create radar images ... the data
   appeared bad, looking like noise." The 312 strips whose `cumindex.tab`
   START_TIME is on/after 2010-12-26 are dropped.
3. All 641 remaining labels were fetched and validated. 53 are
   `MISSION_PHASE_NAME = "COMMISSIONING"` (orbits 224-944, 2009-07-13 to
   2009-09-10) and are dropped: the commissioning collects come from the
   elliptical commissioning orbit and form a separate acquisition regime
   (all 53 are 179-449 samples wide, against 99-117 for the selected nominal strips; in the
   previous selection they carried up to 31% swath-edge fill, darker H/V and
   a lower Re/H ratio). 3 off-nominal nominal-phase geometries are dropped too (incidence
   33.9/35.7°, orbit 4190; 70.3°, orbit 1062, a 1986-sample-wide 158 MB
   strip). Eligible: 585 nominal-mission strips, orbits 1062-6937
   (2009-09-20 to 2010-12-25), all 75 m pixels.
4. 90 strips are taken at index `floor((2i+1)*585/180)` of the (orbit,
   product)-sorted eligible list: 90 distinct orbits 1384-6937 (2009-10-15 to
   2010-12-25), 430,615,312 image bytes (1.76-10.9 MB per strip, median
   ~4.2 MB; shape 1068-6644 lines x 99-117 samples). FOCUS processor version:
   9.0.320 for 20 strips, 10.0.050 for 70.

`sources.tsv` pins product, directory, orbit, image size, image and label MD5
(from the node's MD5 lists) and LINES/LINE_SAMPLES from the label.

## Download (`download.sh`)

Fetches only the 90 labels (~0.6 MB) and images (430.6 MB); files of strips that are not in `sources.tsv` (from an earlier pin set) are removed first. Each label must
match its MD5 and pass: DATA_SET_ID, PRODUCT_ID, BASELINE_X, CENTER_FREQUENCY
7130-7150 (MHz; the label unit `<GHz>` is a known typo), SAMPLE_TYPE PC_REAL,
SAMPLE_BITS 32, BANDS 4, SAMPLE_INTERLEAVED, the four BAND_NAMEs in order,
RECORD_BYTES = LINE_SAMPLES*16, FILE_RECORDS = LINES, 75 m pixels,
MISSION_PHASE_NAME = NOMINAL MISSION, START_TIME before the cutoff, incidence 43-57°. Each image must match its size
(LINES*LINE_SAMPLES*16) and MD5 and decode with H/V intensities non-negative and
the cross-product bound |Re+jIm|^2 <= 1.01*H*V for >= 99% of non-fill pixels (a
band-order or layout error breaks this bound). Resumable `curl -C -` with
stall-based limits.

## Build (`build.sh`, `scripts/minirf.py`)

Each strip is de-interleaved into four samples, one per band, shape
`[LINES, LINE_SAMPLES]`, values unchanged:

| series | band | content |
|---|---|---|
| `h_receive_intensity_f32` | 1 | H RECEIVE INTENSITY, positive, speckled |
| `v_receive_intensity_f32` | 2 | V RECEIVE INTENSITY, positive, speckled |
| `cross_power_real_f32` | 3 | CROSS POWER INTENSITY (REAL), two-signed |
| `cross_power_imag_f32` | 4 | CROSS POWER INTENSITY (IMAGINARY), two-signed |

The intensity and cross-power bands have different statistics (positive
speckle vs. two-signed, mostly positive values: 16.0% of non-fill
Re and 16.5% of non-fill Im values are negative), so each band is its own series rather than one
interleaved stream.

Missing values: swath-edge fill pixels have all four bands exactly 0.0.
They make up 1.14-4.23% of each strip (2.09% pooled). They stay in place to
keep the raster geometry, and each strip's share is recorded as
`zero_fill_share` in the index. A strip with any NaN/Inf, or with more than 25%
fill, is not emitted and is listed in `index/<id>/excluded.json`. `verify.sh`
applies the same rule. Realized: no strip excluded; all 90 strips emitted, 360 samples,
107,653,828 float32 values (430,615,312 bytes, 107,653,828 bytes per series).

Index rows also carry `shape`, `orbit`, `product_id`, `band_index`,
`band_name`, `min`/`max` (taken from the stored float32) and `source_md5`.

## Verify (`verify.sh`, `scripts/verify_samples.py`)

This check is independent of `minirf.py`. It uses its own regex label parser
(including its own `MISSION_PHASE_NAME = "NOMINAL MISSION"` check), re-checks MD5s and sizes, re-derives each band by slicing out 4 of every 16
bytes, and compares the result byte-for-byte with the samples. It re-applies
the exclusion rules and the cross-power bound, then checks the index fields,
the manifest totals and the floors. It also checks for non-constancy, at least
1000 distinct values, a dominant-value share of at most 0.5, intensities that
are at least 99% non-negative, and cross-power bands that take both signs.

## Caveats

- The errata note that the X-band data have not been calibrated. The values
  are relative backscatter in the processor's (FOCUS) units, consistent within
  this X-band product line.
- The strips are narrow (99-117 range samples) and long in azimuth.
- Two FOCUS processor versions are mixed (9.0.320: 20 strips, 10.0.050: 70).
  Mode, frequency, pixel spacing and band layout are identical, and the
  nominal-strip intensity scales agree across the two versions
  (median over strips of the non-fill H median: 0.0197 for 9.0.320 vs 0.0181
  for 10.0.050; per-strip H medians span 0.0035-0.061 within each version,
  so the version gap is much smaller than terrain/latitude variation).
