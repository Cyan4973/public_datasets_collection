# ESO VISTA/VIRCAM UltraVISTA raw Ks chip-1 int32 development

## Outcome

Accepted `eso_vista_vircam_ultravista_ks_raw_ndit_sum_counts_i32`: 40 raw science exposures from UltraVISTA, the ultra-deep near-infrared survey of the COSMOS field.
- Instrument: VIRCAM camera on the 4.1 m VISTA telescope at Paranal.
- Programmes: 179.A-2005, continued as 198.A-2003.
- Setup: Ks filter, DIT 10 s, NDIT 6. The controller sums six double-correlated 10 s reads on board into one 32-bit frame per detector.
- Each sample is the complete 2048x2048 image of detector 1 (`DET1.CHIP1`, chip `ESO-Virgo35`) of one exposure, written as native little-endian int32.

This is the first VIRCAM, VISTA or UltraVISTA material in the local and downstream corpora. It is also the first ground-based wide-field NIR survey raw frame. The existing 32-bit raw-count camera families are space instruments: Kepler FFI, TESS TPF and PSP/WISPR. Strict v2 does not place this family near any of them.

The candidate card had two errors, both corrected and documented in the README:
- It named programme 179.A-2006, which is VIDEO. UltraVISTA is 179.A-2005 continued as 198.A-2003.
- It claimed coverage to 2023. UltraVISTA has no Ks frames after 2021-11, so the scope is 2009-12 to 2021-11.

## Source and rights

- Selection source: ESO TAP `https://archive.eso.org/tap_obs/sync`, table `dbo.raw`. The query is `instrument='VIRCAM' AND dp_cat='SCIENCE' AND filter_path='Ks' AND det_dit=10.0 AND det_ndit=6 AND prog_id LIKE '179.A-2005%' OR '198.A-2003%'`.
  - On 2026-12-23 it returned 33,379 rows (CSV SHA-256 `9c8696ec3bf9a8b3275ca27fb1c3c33f38aa5be091ce6ebad30d49a1859e16c1`) over 81 months.
- Pixel source: `https://dataportal.eso.org/dataportal_new/file/<dp_id>`, served as CFITSIO tile-compressed `.fits.fz`.
  - Only the bytes `[0, extent)` are fetched: the primary HDU plus the complete DET1.CHIP1 extension, about 6.8-7.2 MB per frame.
  - The download totals 281,450,880 bytes, 6.4% of the 4,381,467,840 bytes of the 40 full files.
- Pins per frame in `sources.tsv`: dp_id, full file size, extent, header length and SHA-256, DATASUM, ZDATASUM, DATE-OBS, programme, OB name and TAP release_date.
- License: CC BY 4.0. The ESO data access policy says "All data in the ESO archive retain ESO's copyright, and are distributed according to the terms of the Creative Commons Attribution 4.0 International license (CC BY 4.0)". It adds that raw and processed files "may be distributed by third parties ... Credit to the ESO provenance of the data must be acknowledged, and the file headers preserved."
  - `download.sh` re-fetches the policy page and fails if these sentences disappear.
  - Every pinned release_date is in the past; the latest is 2021-11-30.
  - The README and manifest carry the credit line and citations: McCracken 2012, Dalton 2006, Sutherland 2015.
  - Headers stay with the ESO files, and each sample is referenced by dp_id, as in the accepted HARPS raw-flat recipe.

## Shape and conversion

- Natural record: one detector image, the DET1.CHIP1 extension of one raw exposure. Each file holds 16 independent detector extensions. One fixed chip is taken per exposure, which keeps the gain chain constant and avoids 16 sibling clones. Each sample is a whole image, not a tile.
- Selection uses TAP metadata only and was fixed before any pixel was looked at:
  - month indices `round(i*80/39)` for i = 0..39 over the 81 months with data;
  - the middle frame by dp_id in each selected month;
  - no fallback was needed and there is no content filter.
- Header regime, enforced in download, build and verify:
  - primary header: VIRCAM, SCIENCE, Ks, DIT 10, NDIT 6, NCORRS Double, UltraVISTA programme, ARCFILE equal to the dp_id;
  - extension 1: BINTABLE, ZBITPIX 32, RICE_1, BLOCKSIZE 32, BYTEPIX 4, ZTILE 2048x1, EXTNAME DET1.CHIP1, CHIP NO 1;
  - none of BZERO, BSCALE, BLANK, ZQUANTIZ, ZSCALE, ZZERO, ZBLANK or ZDITHER0 may be present.
- Decoding is a pure-stdlib port of CFITSIO `fits_rdecomp` (32-bit). The heap tiles must be contiguous and fully consumed, and the decoded image must reproduce the archived ZDATASUM exactly.
- Output is 2048x2048 int32 little-endian in FITS order (column fastest). No value is clipped, offset or masked.
- `verify.py` is independent of the build code: it has its own header walker and a byte-wise integer Rice decoder, requires byte identity with each sample, and recomputes ZDATASUM from the emitted samples.

## Accepted output

- Primary series: `vircam_chip1_ks_ndit6_sum_counts_i32` (int32, little-endian)
- Samples: 40 (27 from 179.A-2005 runs A-O, 13 from 198.A-2003 runs A-F; COSMOS pawprints paw1-paw6)
- Values: 167,772,160 (4,194,304 per sample)
- Primary bytes: 671,088,640 (16,777,216 per sample)
- Download: 281,450,880 bytes plus the policy page
- Per-frame medians: 68,083-127,158 (median of medians 95,287)
- Global range: -30,792 to 200,906
- Negative pixels: 0.98-1.25% per frame. Exact zeros: 0.24-0.27% (the mode).
- Pixels above 65535: 89.98-98.32% per frame
- Distinct values: 51,211-69,262 per frame
- Aggregate SHA-256 of the samples concatenated in dp_id order: `c85a62efa9425595a4c82dcde0bb3877a31cc1abc8f86dc95d973adb0eacdeb0`
- Strict v2: verdict OK, not redundant.
  - best_bf 2.47 (top operation `zl.delta_int`); production gap -0.31%.
  - Nearest family `ourairports_elevation_ft`: fdist 0.31, d_bf 0.11, c_top3 0.13.
  - No sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** I re-ran `gate.py`: PASS, no warnings.
- **Verify:** I ran `verify.sh` myself: all 40 samples are byte-identical to an independent re-decode, and manifest totals match (17 s).
- **Build is local only:** `build.sh`, `build.py` and `verify.py` have no network calls (checked by grep). `discover.sh` is author-time only.
- **Bytes, 5 samples** (2009, 2012, 2015, 2018, 2021), read with `struct` and `array`:
  - 99.4-99.6% of pixels use the upper 16 bits; the top byte is only 0x00 or 0xFF (signed, about 18 bits);
  - parity and residues mod 6 are uniform, so there are no hollow or scaled codes;
  - there are 16 readout-channel pedestals and a special low row 0;
  - the negatives sit in a fixed defect cluster near the chip centre-left, the same in every epoch;
  - this is the expected look of an uncalibrated HgCdTe frame.
- **ZDATASUM recomputed independently:** my own ones-complement sum of the big-endian image equals the pinned archive ZDATASUM (2011-01 and 2019-02 samples), and the sample SHA-256 matches the index.
- **No near-duplicates:** consecutive frames share only about 0.25% identical pixels and differ by about ±40k ADU of sky.
- **Rights:** I read the saved ESO policy page. The CC BY 4.0 and raw-data redistribution sentences are present. Handling matches the accepted `eso_harps_ham_tungsten_flat_raw_frames_u16`.
- **Novelty:**
  - `novelty.py --terms vircam vista ultravista` finds only unrelated PulmoVista, Vista Medical and CMS columns.
  - The `--type`, `--instrument` and `--archive` queries return 0.
  - `novelty.py --url` crashes inside the tool on another recipe's URL ("Invalid IPv6 URL"), so I grepped `datasets/` and `staging/` for the ESO hosts instead. The only hits are the 5 accepted ESO recipes, from other instruments.
- **Width:** honest. 90-98% of pixels exceed 65535, and negative codes need a signed type.
