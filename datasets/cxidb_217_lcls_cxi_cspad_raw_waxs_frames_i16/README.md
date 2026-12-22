# CXIDB 217: LCLS CXI CSPAD raw single-shot frames (freezing water drops), int16

This recipe collects raw, uncorrected single-shot frames from the CSPAD
detector at the LCLS CXI instrument. The data come from CXIDB deposition 217:
Kalita et al., "Microstructure and crystal order during freezing of
supercooled water drops", Nature 620 (2023). Each sample holds one XFEL shot,
the full 2.3-Mpixel readout (32 ASICs x 185 x 388 = 2,296,960 values) of the
14-bit ADC codes. The codes are stored as little-endian int16 exactly as
published.

## Material

- **Detector:** the CSPAD (Cornell-SLAC hybrid Pixel Array Detector), with a
  fixed-gain 14-bit ADC and 2x1 sensors. The values are raw. No pedestal,
  common-mode, gain or geometry correction is applied, and no mask.
- **What a frame contains:** a per-pixel dark level of about 1,000-1,250 ADU,
  plus read noise, plus fixed dead (0) and hot/saturated (16383) pixels. Only
  in **hit** frames is the wide-angle scattering of the falling microdrop
  added on top: the diffuse liquid-water ring in early freezing stages, ice
  Bragg spots later. About a third of the frames (30-39 of 94, depending on
  the threshold; see the census below) are X-ray misses and hold no visible
  scattering.
- **Special codes:** 0 marks dead pixels and 16383 marks saturated pixels.
  Both are kept as recorded, and the index counts them for each shot.
- **Homogeneity:** only pure-water runs R061-R092 are used. README.TXT
  states that these runs share the Shift3 geometry, mask and pedestal files.
  The AgI-doped runs (R154-R164) and the dust-doped runs (R177-R184, Shift5)
  are excluded. Freezing stages 1-7 differ only in scattering content, not
  in detector regime.
- **Dark-referenced census (X-ray misses):** build.sh computes this on a 1/97
  pixel subsample (23,680 pixels per shot) and writes it to
  `filtered/<id>/build_summary.json` under `dark_referenced_census`. It also
  copies `share_gt50_above_dark` and `no_visible_scattering` into each index
  row.
  - `dark_ref[p]` is the per-pixel 10th percentile across all 94 shots.
  - A shot is an X-ray miss (`no_visible_scattering`) when fewer than 2% of
    its pixels exceed `dark_ref` by more than 50 ADU.
  - Realized: **30 of 94 shots are X-ray misses**, holding only the dark
    level, read noise and the fixed dead and hot pixels (85-89 zeros and
    4-7 codes of 16383 per miss frame). By stage: 1:1/4,
    2:4/7, 3:1/23, 4:2/3, 5:2/5, 6:14/32, 7:6/20, so misses occur in every
    stage.
  - The threshold is not sharp. 37 shots are under 0.05 and 39 under 0.10.
    After that the values jump from 0.072 to 0.157, so 39 shots are
    miss-like.
  - Quantiles of `share_gt50_above_dark`: min 0.000, p10 0.0005, p25 0.015,
    median 0.455, p75 0.599, p90 0.647, max 0.750.
  - Misses do not come from failed pulses. Mean pulse energy is 2.81 mJ for
    misses and 3.08 mJ for hits.
  - Miss frames from different runs are near-duplicates of each other. Over
    413 cross-run pairs of misses, the pixel-wise median absolute difference
    is 4 ADU (p10-p90: 4-5). Between 54% and 69% of pixels lie within ±5 ADU
    (median 62%), and 6.7% are identical (p10-p90: 5.7-7.6%). For the 19
    purest misses (share < 0.005), 67% lie within ±5 ADU and 7.3% are
    identical.
  - The acceptance review measured on a 1/31 subsample: 35 misses, 70-76%
    within ±5 ADU, about 8% identical. The realized figures above are a
    little lower, from a different subsample and a different pair set.
  - Both are in the same range as the accepted
    `cxidb_13_lcls_amo_pnccd_spi_frames_i16`: about 9.5% identical, about
    5 ADU.
  - **Misses are kept deliberately.** They are natural raw readouts of the
    shots the depositors chose by optical stage. This follows the cxidb_13
    precedent of no hit/miss selection. No shot is filtered.
- **Across-shot-median report (less informative):** the same summary also
  gives each shot's share of pixels deviating from the across-shot per-pixel
  median.
  - Share deviating by more than 50 ADU: 14.5% minimum, 35.2% median, 74.0%
    maximum. More than 20 ADU: median 59.2%. More than 200 ADU: median
    2.1%.
  - Per-shot median absolute deviation: 13 / 30 / 333 ADU (min / median /
    max).
  - This statistic **understates the dark content.** About two thirds of
    the shots are hits, so the across-shot median itself carries ring
    signal. Even a pure dark frame then "deviates" from it over the ring
    region. Use the dark-referenced census above instead.
  - Within one file, shots are also close. In R063Stage4 the same pixel in
    two shots differed by a median of 3 ADU, while neighbouring pixels in
    one shot differed by a median of 37 ADU.
- **Strict v2 (local run, 2026-12-21):** verdict OK, with no redundant series
  and no sibling clones. Best single-op ratio is 1.95 (zl.entropy). The
  nearest neighbour is `nasa_heasarc_batse_cont_counts_i16` (feature
  distance 0.259), followed by ChemCam LIBS u16 spectra (0.29-0.30) and Klein
  sidescan u16 (0.30). None of them are clones.

## Source layout

Each `R0xxStageN.h5` file is HDF5 written by MATLAB:

- superblock v0, a symbol-table root group, v1 object headers;
- `DetAllType`: int16 LE, C-order shape (32,185,388,N), contiguous. The shot
  axis is the fastest, so the value of pixel p in shot k is element
  p*N + k;
- `EvtAllType`: uint32 event numbers, N values;
- `EngAllType`: float32 pulse energies in mJ, N values.

The `DetAllType` data address comes from its layout message. It is 0x800 in
small files and 0x798 in R071Stage3.h5. Because the shot axis is innermost,
no per-shot byte range exists, so whole files are downloaded.

## Selection (fixed)

`discover.sh` fetched the directory listing and sent one HEAD request for
each of the 153 pure-water files. `scripts/select_pins.py` then kept:

1. every file with Content-Length <= 20 MiB (33 files, stages 1, 2, 4, 5,
   6 and 7);
2. the smallest file of each stage still uncovered. Only stage 3 was
   uncovered, which added R071Stage3.h5 (23 shots).

That gives 34 files and 94 shots from 21 runs. Shots per stage are 1:4, 2:7,
3:23, 4:3, 5:5, 6:32 and 7:20. The download is 431,898,760 bytes. The
primary output is 94 x 4,593,920 = 431,828,480 bytes. The pins (name,
Content-Length, shot count, Last-Modified, ETag) are in `scripts/pins.tsv`.

## Running

```bash
bash staging/cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16/download.sh
bash staging/cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16/build.sh
bash staging/cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16/verify.sh
```

**download.sh**
- Checks the CC0 statement on id-217.html, the run-group statement in
  README.TXT, and that every pinned file is still in the listing.
- Fetches each file with `curl -fL -C -` (resumable, with stall-based
  limits).
- Checks the exact size, then validates the HDF5 structure, the shot count
  and the 0..16383 range of every value. An invalid payload is deleted and
  is fatal.

**build.sh**
- Runs the synthetic self-test.
- Writes one sample per shot to
  `samples/<id>/cspad_raw_adc_i16/R0xxStageN_shotKKK.bin`, plus
  `index/<id>/samples.jsonl`.
- Writes `filtered/<id>/build_summary.json`, with the dark-referenced miss
  census and the across-shot-median report, and prints both in the build
  log. Reporting only: no shot is removed.

**verify.sh**
- Re-derives every shot independently, with its own minimal HDF5 walk and
  byte-strided slicing, and byte-compares it with the sample.
- Re-applies the range and degeneracy rules, and checks the index, the
  stage coverage and the manifest totals.

Logs go to `.data/logs/cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16/`.

## Licence

CC0. The id-217.html page reads: "Licensed under the CC0 Public Domain
Dedication Waiver. Please give proper credit via citations according to
established scientific practice." Its JSON-LD license field is
`http://creativecommons.org/about/cc0`.

## Nearest families

- `cxidb_185_euxfel_agipd1m_raw_analog_adc_u16`: EuXFEL AGIPD raw analog
  ADC, a different detector technology with adaptive gain and per-cell
  pedestals of about 3,100-5,500 ADU.
- `cxidb_13_lcls_amo_pnccd_spi_frames_i16`: LCLS AMO pnCCD frames.
- Other raw-pedestal detector frames, such as JWST and HARPS raw frames.
