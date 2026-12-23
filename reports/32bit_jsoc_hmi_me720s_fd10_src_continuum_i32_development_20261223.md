# SDO/HMI ME_720s_fd10 source-function continuum int32 development

## Outcome

Accepted `jsoc_hmi_me720s_fd10_src_continuum_i32`. It collects the `src_continuum` segment of the Stanford JSOC full-disk Milne-Eddington inversion series `hmi.ME_720s_fd10`. That segment is the per-pixel source-function continuum term S0 (DN/s), fitted by VFISV to SDO/HMI 720 s full-Stokes Fe I 617.3 nm data.

The local corpus has no other inversion source-function parameter. The other HMI families measure different quantities from different series and files:
- `nasa_heliocloud_sdo_hmi_dopplergram_i16`: LOS velocity
- `nasa_heliocloud_sdo_hmi_vector_br_i32`: radial field
- `jsoc_hmi_b720s_fulldisk_disambig_confid_codes_u8`: confidence index
- `jsoc_hmi_b720s_fulldisk_info_map_quality_word_u32`: quality bit word
- `jsoc_hmi_sharp_patch_masks_u8`: patch masks

## Source and rights

- Source: JSOC DRMS series `hmi.ME_720s_fd10`, segment `src_continuum` (series_struct: type int, units DN/s, 4096x4096).
- Records: 14 records at 00:00:00 TAI, on day 1 of every 9th month from 2017-01 to 2026-10. Day 2 is used for 2017-01 and 2019-04, because their day-1 records have QUALITY != 0.
- Every record has QUALITY 0x00000000 and one processing regime: INVCODEV `vfisvcombine FD10 2013 Apr. 30; uses time-dependent HMI filter phase maps`, CODEVER4 `vfisv.c,v 1.36`.
- Pins: `sources.tsv` (sha256 `4667bba8…25d2a1`) records size, FITS DATASUM and CHECKSUM, INVNPRCS and limb geometry for each file.
- Download: 14 RICE_1 FITS files, 326,407,680 bytes. Current SUMS paths are resolved by one `jsoc_info rs_list` query; no export.
- License: JSOC CC0 Notice (`http://jsoc.stanford.edu/JSOC_Data_Policy.html`). It waives all copyright and related rights to data "stored and distributed from JSOC data series names sdo.X, hmi.X, and aia.X". `hmi.ME_720s_fd10` is an hmi.X series.
- Attribution requested: "Courtesy of NASA/SDO and the AIA and HMI science teams."

## Shape and conversion

- One natural record is the `src_continuum` FITS file of one T_REC: a whole 4096x4096 CCD image.
- Each Rice tile (one image row) is decoded losslessly. The stored int32 codes are written as little-endian int32, in FITS storage order, bit for bit.
- BSCALE 0.1 is documented, not applied. Off-limb BLANK INT_MIN stays in place; it must be exactly the off-limb pixels of the pinned disk geometry, and the valid count must match INVNPRCS within 0.1%.
- Nothing is remapped, cropped, tiled or concatenated.
- Records before 2016-06 were produced by older VFISV builds (vfisv.c 1.24/1.25 and 1.33, interleaved in the early years) and are excluded.
- CALVER64 changes once, in 2021 (0x42012 to 0x10042012). The value is recorded per sample; units, scale, BLANK and the inversion code are unchanged.

## Accepted output

- Series: `src_continuum_code_i32` (int32, little-endian, primary, native_numeric)
- Samples: 14 × 67,108,864 bytes
- Primary values: 234,881,024
- Primary bytes: 939,524,096 (cap 1,000,000,000)
- Valid codes over all images: 7,160..351,268 (716-35,127 DN/s)
- Per-image mean of valid codes: 73,193..107,842 (std 25,554..50,555)
- Valid codes above 65535: 50.0%..70.7% per image
- Distinct valid codes per image: 172,829..216,406
- BLANK share per image: 29.77%..34.39%
- Valid pixels vs INVNPRCS: equal within 8 px on every image; valid/(pi R^2) 0.99999..1.00000
- Non-positive valid codes: 0
- Strict v2: STRONG
  - best_bf 1.94, top op `zl.delta_int`, gap -5.04%
  - nearest family: `nist_mds2_3979_evofinder_bullet_lea_x3p_height_f32` at fdist 0.436
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py staging/jsoc_hmi_me720s_fd10_src_continuum_i32` passed with no warnings.
- **verify.sh:** I ran it myself; exit 0 in 16.7 s on 7 of 192 cores. I read verify.py: it does not import the builder, re-decodes every row with a byte-wise fits_rdecomp port, compares the rows to the samples byte for byte, re-applies the limb, INVNPRCS and degeneracy policy, and recounts the index statistics.
- **Independent decode:** my own bit-string Rice decoder, written separately from both recipe decoders, matched 10 rows each of 20170102, 20220401 and 20261001 byte for byte. That includes the first and last rows (all BLANK) and the central rows.
- **Value checks:**
  - 16-19-bit codes, with 50-71% of codes above 65535.
  - gcd 1 and a uniform last digit, so there is no widened lattice.
  - The most frequent valid value covers 4e-5 of pixels, so there are no fit-bound pile-ups.
  - Real pixel-to-pixel texture on a large-scale S0 pattern, which is a known trait of the S0/S1 fit.
  - Corners and off-disk pixels are BLANK.
  - All 14 sample sha256 values are distinct.
- **Regime probe:** one jsoc_info metadata probe confirmed the regime split. 2011.10.01 used `vfisv FD10 2012 Jun. 23` / 1.25. 2014.04.01 and 2016.04.01 used 1.33. 2016.06.01 used `vfisvcombine` / 1.36. The narrowing to 2017+ is therefore justified.
- **Rights:** I read the saved CC0 notice. No credentials appear in any script. build.sh and build.py read only local files.
- **Novelty:** term search and a manifest grep for ME_720s and src_continuum found nothing outside this candidate. novelty.py `--url` crashes on an unrelated bracketed corpus URL. The breadth keys have 0 existing members.
- **Volume:** 14 samples is bound by the 1 GB cap at 67 MB per whole image. That matches the accepted info_map u32 (14 samples) and Br i32 (13). Tiling to raise the count would break collect-not-prepare.
