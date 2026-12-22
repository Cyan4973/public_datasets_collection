# CXIDB 217 LCLS CXI CSPAD raw single-shot frames int16 development

## Outcome

Accepted `cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16` after one documentation-only repair.

The recipe collects raw, uncorrected single-shot frames from the CSPAD (Cornell-SLAC hybrid Pixel Array Detector) at the LCLS CXI instrument. The frames record wide-angle X-ray scattering from falling pure-water microdrops at 9.5 keV, grouped by an empirically defined freezing stage (1-7). Source: Kalita et al., "Microstructure and crystal order during freezing of supercooled water drops", Nature 620 (2023).

It is the third raw XFEL detector family at 16 bits, after:
- `cxidb_185_euxfel_agipd1m_raw_analog_adc_u16`, AGIPD adaptive-gain raw analog ADC;
- `cxidb_13_lcls_amo_pnccd_spi_frames_i16`, dark-subtracted pnCCD.

It is the first fixed-gain hybrid-pixel 14-bit CSPAD source, and Strict v2 measures it as a separate regime (verdict OK).

The first judge found the data accept-quality but the documentation wrong: about 40% of frames are X-ray misses, yet the recipe claimed that every frame carries scattering. The repair added a dark-referenced census and corrected the README and manifest. Sample bytes did not change: all 94 sha256 values are identical to the first build.

## Source and rights

- **Source:** CXIDB entry 217, `https://cxidb.org/data/217/X-ray_diffraction_data/`, which holds 160 HDF5 files (about 90.7 GB, about 19,700 shots).
  - 153 files are pure-water runs R061-R092.
  - Excluded: the AgI-doped runs (R154-R164) and the dust-doped runs (R177-R184).
- **Pins:** 34 files, pinned by name, Content-Length, shot count, Last-Modified and ETag in `scripts/pins.tsv`, 431,898,760 bytes in total. CXIDB publishes no checksums, so `download.sh` writes `SHA256SUMS.realized`.
- **Licence:** CC0 1.0. id-217.html states "Licensed under the CC0 Public Domain Dedication Waiver." and its JSON-LD carries `license: http://creativecommons.org/about/cc0`. This covers the whole entry. `download.sh` fails if either statement disappears.
- **Homogeneity evidence:** README.TXT states that R061-R092 are pure water, that the HDF5 files hold "the raw (uncorrected) output of the CSPAD 2D X-ray detector", and that the Shift3 calibration applies to R061-R092.

## Shape and conversion

- **Natural record:** one XFEL shot, i.e. one full CSPAD readout of 32 ASICs x 185 x 388 = 2,296,960 values.
- **Source layout:** each `R0xxStageN.h5` holds `DetAllType`, a contiguous little-endian int16 dataset of C-order shape (32,185,388,N) with the shot axis fastest. Shot k is `a[k::N]`.
- **Decode:** a pure-stdlib HDF5 reader (superblock v0, symbol-table root, v1 object headers, contiguous layout). The data address comes from the layout message: 0x800, or 0x798 for R071Stage3.
- **Output:** values are written unchanged as little-endian int16. Every value is checked to lie in 0..16383 (native 14-bit codes).
- **No processing:** no pedestal, common-mode, gain, geometry or mask correction is applied. Dead (0) and saturated (16383) codes are kept.
- **Auxiliary data:** event number and pulse energy go to index rows only.
- **Selection (fixed rule):** every pure-water file of 20 MiB or less (33 files), plus the smallest stage-3 file (R071Stage3, 23 shots), all shots of each file. That gives 21 runs and shots per stage 1:4, 2:7, 3:23, 4:3, 5:5, 6:32, 7:20.

## Accepted output

| quantity | value |
|---|---|
| samples | 94 |
| primary values | 215,914,240 |
| primary bytes | 431,828,480 (4,593,920 per sample) |
| download bytes | 431,898,760 |
| value range | 0..16383 in every frame |
| per-ASIC dark level | about 1,141-1,322 ADU |
| dead / saturated pixels per frame | 85-92 / 4-7 |
| distinct values per frame | 1,150-6,070 |
| X-ray misses (dark census, share >dark+50 ADU < 0.02) | 30 of 94; 37 under 0.05, 39 under 0.10 |
| misses per stage | 1:1, 2:4, 3:1, 4:2, 5:2, 6:14, 7:6 |
| cross-run miss pairs (413) | median \|diff\| 4 ADU, 62% within ±5 ADU, 6.7% identical |
| Strict v2 | OK. best_bf 1.95 (zl.entropy), gap −1.31%; nearest `nasa_heasarc_batse_cont_counts_i16` at fdist 0.259, d_bf 0.163, c_top3 0.231 |

Misses are kept on purpose. They are natural raw readouts of shots the depositors chose by optical stage, and the accepted cxidb_13 recipe likewise made no hit/miss selection. The census is reporting only; no frame is filtered.

## Judge checks

- **gate.py:** PASS, no warnings.
- **verify.sh (my own run):** exit 0. The selftest passed. The independent HDF5 walk re-derived all 94 shots by byte-strided slicing and byte-compared them. Index, stages 1-7 and manifest totals match.
- **build.sh:** runs only local scripts. No network code, credentials or tokens appear outside `download.sh`/`discover.sh`.
- **De-interleave and geometry:**
  - two misses in the same file differ by 3 ADU at the same pixel, against 36-37 ADU between neighbouring pixels;
  - row means are smooth within an ASIC and jump at ASIC boundaries;
  - hit-to-hit frames differ by a median of 30 ADU.
- **Census reproduced on a different subsample** (1/31 at offset 13):
  - 36 misses under 0.02, 39 under 0.05, 40 under 0.10; the values cluster at the 0.02 threshold, which is why the build counts 30;
  - cross-run miss pairs: 4 ADU median difference, 63% within ±5 ADU, 6.9% identical;
  - miss frames keep 7.9 bits of order-0 entropy, so they are not degenerate.
- **Documentation matches the realized output:** every census figure in the README and manifest matches `build_summary.json` exactly.
  - Minor overstatement: "misses do not come from failed pulses". One miss had a 0.16 mJ pulse and two had about 1.5 mJ, though the median miss pulse energy (3.05 mJ) is normal.
- **Licence:** I read the CC0 sentence and the JSON-LD cc0 in the downloaded id-217.html myself.
- **Novelty:**
  - `novelty.py --terms` finds no CSPAD or CXIDB 217 match locally, in the registry, the ledger, or downstream;
  - `--url` crashes in urlparse (a tool bug), so I grepped for the host path instead: only this candidate;
  - `--type`/`--instrument` return 0 matches;
  - the only same-archive family is cxidb_185.
- **Caveats, all disclosed in the README:**
  - about one third of the frames are near-duplicate dark readouts;
  - R071Stage3 alone supplies 24% of the samples;
  - the selection favours small files.
