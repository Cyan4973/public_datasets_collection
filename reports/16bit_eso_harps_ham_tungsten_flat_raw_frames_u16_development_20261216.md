# ESO HARPS raw tungsten echelle flat frames uint16 development

## Outcome

Accepted `eso_harps_ham_tungsten_flat_raw_frames_u16`: 24 complete raw calibration exposures of HARPS, the fibre-fed cross-dispersed echelle spectrograph on the ESO 3.6m telescope at La Silla. In each one, the calibration unit feeds the tungsten-halogen lamp into both science fibres. Each sample is the full 2-chip EEV 2k4k mosaic as archived, stored as native uint16 ADU.

This is the first ground-based echelle-spectrograph raw CCD family in the corpus. It is still a 16-bit astronomical detector frame, a modality the corpus already has (JWST NIRCam uncal ramps, IRIS FUV, STEREO COR2, TRACE, Hinode SP). The novelty is therefore new content in a known modality (curved echelle order-pair traces over a bias floor, with pre/overscan bias columns), not a new modality as the scout card claimed.

The Strict v2 breadth verdict is OK. The nearest family is `noaa_isd_lite:isd_slp` at fdist 0.208 (d_bf 0.46, c_top3 0.47). The best compression ratio is 2.09 via `zl.range_pack`, with a production gap of -0.75%. The redundant, sibling, fill and interleave lists are all empty.

## Source and rights

- **Source:** ESO Science Archive Facility, `https://dataportal.eso.org/dataportal_new/file/<dp_id>` (`<dp_id>.fits.Z`, Unix compress LZW), with anonymous HTTPS downloads fetched sequentially.
- **Selection:** ESO TAP `dbo.raw` with `instrument='HARPS'`, `dp_type='LAMP,LAMP,TUN'`, `tpl_id='HARPS_ech_cal_tunAB'`, exposure 24.99-25.0 s, 2018-2022. On 2026-12-16 this returned 9,009 rows.
- **Pins:** each of the 24 dp_ids is pinned in `sources.tsv` with its size, the SHA-256 of its first 128 KiB compressed, its DATE-OBS, EXPTIME, and the length and SHA-256 of its primary header. ESO publishes no checksums, so the full `.Z` and decompressed-FITS SHA-256s were recorded at download in `download_plan.tsv`.
- **Download:** 584,125,266 B of `.fits.Z`, plus the 30 KB policy page as evidence.
- **License:** CC BY 4.0. The ESO data access policy says: "All data in the ESO archive retain ESO's copyright, and are distributed according to the terms of the Creative Commons Attribution 4.0 International license". It allows third parties to redistribute raw files with ESO credit and the file headers preserved, and says: "All calibration data are public immediately after the observations." All 24 frames are DPR.CATG CALIB from programme 60.A-9036(A). `download.sh` re-checks these sentences.
- **Header clause:** the repository commits recipes, not files, and the samples are decoded pixel arrays, which CC BY 4.0 permits as an adaptation. The original files and their headers stay at ESO under the dp_ids, which the index records with DATE-OBS, programme and source SHA-256. This matches the accepted ESO precedents (`eso_espresso_singlehr_s1d_stellar_flux_f64`, `eso_vlti_gravity_hires_oifits_vis2_closure_phase_f64`).
- **Attribution:** the manifest `citation` carries the ESO raw-data acknowledgement and Mayor et al. (2003).

## Shape and conversion

- **Natural record:** one raw HARPS exposure file holds a header-only primary HDU plus two `XTENSION='IMAGE'` HDUs, BITPIX 16, 2148 x 4096, BZERO 32768, in chip-index order. One sample is one file: chip 1 then chip 2, shape [2, 4096, 2148], 17,596,416 values, 35,192,832 B. Each row is 50 prescan + 2048 active + 50 overscan columns.
- **Selection rule:** the first exposure (`tpl_expno = 1`) of the first sequence on or after each even-month 15th, within the same month. That gives 24 of 29 targets: 5 in 2018, 6 in 2019, 3 in 2020, 5 in 2021 and 5 in 2022. The skips are 2020-04, 2020-06 and 2020-08 (La Silla COVID shutdown), and 2021-04 and 2022-12 (no qualifying sequence).
- **Regime check:** download, build and verify all enforce the same header regime: INSTRUME, TELESCOP, DPR CATG/TECH/TYPE, TPL ID, INS MODE, lamp 6 HALO on, DET CHIPS/OUTPUTS 2, READ SPEED `416kHz,1,high`, 1x1 binning, window 4296x4096, EXPTIME, per-extension geometry, BZERO/BSCALE, chip index order, pre/overscan 50/50, zero padding, and no trailing bytes.
- **Conversion:** decode the `.Z` with a pure-stdlib LZW decoder, which must equal the `gzip -dc` decode recorded at download. Then read the big-endian int16 values, add 32768 and write little-endian uint16 in FITS order. There is no trimming, bias subtraction, normalisation or masking.
- **Degeneracy checks:** build and verify fail on duplicate frames, and on any chip whose bias falls outside 100-600, whose median falls outside 100-2000, whose p99 is below 1500, that has fewer than 2000 distinct values, where one value covers more than 8% of pixels, or where more than 0.1% of pixels sit at 65535.

## Accepted output

- Primary series: `harps_tungsten_flat_adu_u16` (uint16, little-endian, native_numeric)
- Samples: 24
- Values: 422,313,984
- Bytes: 844,627,968
- Sample size: 17,596,416 values (35,192,832 B) each
- Value range: 158-65,535 ADU

Per-chip ranges over the 24 frames:

| chip | bias (pre/overscan median) | image median | p99 | distinct values | max dominant share |
|---|---|---|---|---|---|
| 1 | 248-259 | 312-366 | 16,965-31,088 | 25,833-41,373 | 1.2% |
| 2 | 176-185 | 195-215 | 6,548-14,213 | 9,542-24,985 | 3.5% |

- **Saturation:** 2-16 pixels per frame read 65,535 on chip 1 (hot pixels or cosmic rays). Chip 2 never saturates (maximum 9,907-26,750).
- **Lamp ageing:** chip 1 p99 declines steadily from 31k (2018-04) to 17k (2022-10).

## Known errata (non-blocking, documentation only)

- `README.md` scope line says "422,309,984 values". The realized and manifest-consistent figure is 422,313,984 (24 x 17,596,416).
- The index key `gain_e_per_adu_header` is mislabeled. The header card `ESO DET OUT1 GAIN = 0.75 / Conversion from electrons to ADU` is in ADU/e-, which the manifest states correctly; CONAD 1.33 is the e-/ADU figure.
- The `scripts/unlzw.py` docstring says verify.py uses it. In fact build.py uses it, and verify uses `gzip -dc`.
- The scout card labels novelty `new_modality`. The correct kind is `new_content_same_modality`, and the builder summary already says so.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/eso_harps_ham_tungsten_flat_raw_frames_u16` passes with no warnings: values 422,313,984, bytes 844,627,968, samples 24, median 17,596,416.
- **verify.sh:** I ran `bash staging/.../verify.sh` myself. It exited 0 in about 50 s, reporting samples=24 bytes=844627968 values=422313984 and years 2018:5, 2019:6, 2020:3, 2021:5, 2022:5. Its decode path is independent of build's: gzip vs pure LZW, a separate card reader, and an XOR+byteswap conversion cross-checked with struct.
- **Local-only build:** build.sh, build.py, verify.py, harps_fits.py, unlzw.py and selftest.py contain no network access. They read only `.data/downloads`. No credentials anywhere.
- **Independent bytes:** with my own script, I ran `gzip -dc` and walked the headers by END card. Unpacking with struct `>h` + 32768 on frames 2018-12-15 and 2022-02-15, rows 0/1/1234/2047/3000/4095 of both chips, gave 0 mismatches against the stored samples. Both FITS files end exactly at the second HDU.
- **Width honesty:** the low 3 bits are uniform (0.122-0.127) across 4 frames, so the values are not widened or MSB-aligned. The full 16-bit range is used.
- **Content:** pre/overscan columns read 250-256 / 247-252 (chip 1) and 177-187 (chip 2). Row 2048 crosses 2000 ADU 91 times on chip 1 and 52 on chip 2, the echelle order-pair traces. Profiles along the dispersion are smooth.
- **Near-duplicates:** adjacent frames share 2.2-3.7% identical pixels, mean |diff| is 79-425 ADU, and zlib on the frame difference reaches only 1.51-1.65 vs 1.36-1.43 on a single frame. The frames are independent exposures.
- **Rights:** I fetched the ESO data access policy page and confirmed the CC BY 4.0, third-party redistribution and calibration-public sentences. ESO precedent for decoded-array recipes exists. The header PI-COI field is the calibration placeholder 'Condor', and no header cards are emitted.
- **Novelty:**
  - `novelty.py --terms` found no HARPS or echelle matches locally or downstream.
  - `--type/--instrument/--archive` gave same type 0, same line 0, and same archive 2 (both 64-bit processed products).
  - `novelty.py --url` crashes on an existing recipe URL (Invalid IPv6), so I grepped manifests for the ESO hosts by hand.
  - `--list-width 16` confirms that other 16-bit raw astronomical CCD families exist, hence `new_content_same_modality`.
  - Strict v2, measured by the driver: OK, not a clone.
