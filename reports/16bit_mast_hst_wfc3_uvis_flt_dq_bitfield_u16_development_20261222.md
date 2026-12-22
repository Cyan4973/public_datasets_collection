# HST WFC3/UVIS calwf3 FLT DQ bitfield uint16 development

## Outcome

Accepted `mast_hst_wfc3_uvis_flt_dq_bitfield_u16`. Each sample is the whole per-pixel data-quality (DQ) bitfield of one HST WFC3 UVIS CCD chip in one calibrated (calwf3 `_flt.fits`) full-frame imaging exposure. Samples are native 16-bit words stored as little-endian uint16.

The material is new content in a known modality (`new_content_same_modality`):
- At 16 bits, the corpus already holds `ps1_gpc1_ipp_warp_mask_bitfield_u16` (warped sky-cell masks) and the MOD09A1 state QA words.
- At 32 bits, `mast_jwst_nircam_sw_rate_dq_flag_word_u32` is the closest analogue.

This recipe adds detector-frame DQ planes from a different pipeline (calwf3) with its own flag vocabulary. The content has three parts:
- static bad columns, hot and unstable pixels, and charge traps, whose density grows as the CCDs age;
- field-dependent saturation;
- per-exposure AstroDrizzle cosmic-ray flags.

Strict v2 measured it **STRONG**. The nearest family is the PS1 warp mask at fdist 0.993 (best_bf 44.6 here vs 79.5).

## Source and rights

- **Source:** 24 calwf3 `*_flt.fits` objects in the anonymous MAST public bucket. URL pattern: `https://stpubdata.s3.amazonaws.com/hst/public/<ipppss[:4]>/<rootname>/<rootname>_flt.fits?versionId=...`.
- **Pins per file** (in `sources.tsv`): S3 versionId, ETag, object size, CAL_VER, CRDS context, BPIXTAB, every HDU offset, a header SHA-256, and SHA-256s for both DQ data units (frozen after the first download).
- **Pipeline:** all files are CAL_VER `3.8.0 (Aug-24-2026)`, OPUS `HSTDP 2026_3`, CRDS `hst_1377.pmap`.
- **Selection:** `discover.sh` makes metadata probes only.
  1. `Mast.Caom.Filtered` query (HST, WFC3/UVIS, F606W/F814W, PUBLIC, science) returned 33,292 rows.
  2. Per year, associations are walked in `sha256('hst-wfc3-uvis-flt-dq:'+obs_id)` order, one per proposal.
  3. The first `EXP-DTH` member of each association is probed.
  4. 183 associations were probed and 24 accepted.
- **License:** the MAST Data Use Policy states "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use." The judge fetched it live.
  - Its exceptions are exclusive-access data, HLSPs (CC BY 4.0) and DSS/GSC (CC BY-NC-SA). None covers public HST calwf3 pipeline products from the anonymous `hst/public/` prefix (CAOM `dataRights=PUBLIC`).
  - `download.sh` re-checks the page at download time.

## Shape and conversion

- **Natural record:** one DQ image extension (4096 x 2051) of one FLT file. EXT 3 = DQ,1 = CCDCHIP 2, and EXT 6 = DQ,2 = CCDCHIP 1. The two chips are separate samples, never interleaved or tiled.
- **Download:** only six byte ranges per file: the primary header, SCI/ERR headers, and the two DQ header+data units, with DQ in 4 MiB sub-ranges.
  - Every reply must be HTTP 206 with the exact Content-Range, the pinned ETag and the pinned x-amz-version-id. `--max-filesize` blocks a whole-file fallback.
  - Download is 808,599,936 bytes against about 4.05 GB of full files.
- **Decode:**
  - The FITS header blocks are walked for every file, with no hard-coded offsets.
  - Asserted: XTENSION=IMAGE, EXTNAME=DQ, BITPIX=16, NAXIS 4096x2051, and no BZERO/BSCALE/BLANK.
  - Asserted: no word has bit 15 set. The big-endian int16 words are then byte-swapped to little-endian uint16 with identical bits and no remap.
- **Regime filters:**
  - Header: SUBARRAY=F, OBSTYPE=IMAGING, OBSMODE=ACCUM, EXPFLAG=NORMAL, ASN_MTYP=EXP-DTH, CRCORR=OMIT, a full-frame UVIS aperture, EXPTIME 340-720 s, one CAL_VER.
  - Content: bit 4096 present, bit 8192 absent, at least 6 distinct words, non-constant, no duplicates.
- **Scope:** narrowed honestly to 2009-2020. On 2026-12-22, every probed 2021-2025 FLT was still calwf3 3.7.3, and the recipe keeps one pipeline version. Seven 3.7.3 files from 2019-2020 were skipped.

## Accepted output

- Series: `wfc3_uvis_flt_chip_dq_bitfield_u16` (primary, `native_numeric`, uint16 LE, shape [2051, 4096])
- Exposures: 24, two per calendar year 2009-2020, from 24 distinct proposals and 24 associations (DATE-OBS 2009-08-07 .. 2020-12-09)
- Filters: F814W 16, F606W 8
- Apertures: UVIS 9, UVIS-CENTER 8, UVIS-FIX 3, UVIS1 2, UVIS2 2
- EXPTIME: 348-700 s
- Primary samples: 48 (16,801,792 bytes / 8,400,896 values each)
- Primary values: 403,243,008
- Primary bytes: 806,486,016
- Download bytes: 808,599,936
- Zero ("no flag") share per chip: 0.9285-0.9835 (median 0.9555). It falls from about 98.3% in 2009 to about 93% in 2020.
- Distinct words per chip: 23-56; maximum word 5136-6416
- Strict v2: STRONG, best_bf 44.61, top op `zl.sparse_num`, gap_pct +0.21. Nearest is `ps1_gpc1_ipp_warp_mask_bitfield_u16` (fdist 0.993, d_bf 0.58, c_top3 0.84). No redundant series, sibling clones or interleave warnings.
- The fill warning (mode share 0.9845) is justified: 0 is the native good-pixel word, not padding.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/mast_hst_wfc3_uvis_flt_dq_bitfield_u16` → PASS, no warnings.
- **verify.sh**, run by the judge: `verify_ok samples=48 bytes=806486016 files=24`. verify.py is independent of `hst_dq.py`. `build.sh` reads only local pieces, `sources.tsv` and `download_plan.tsv`; network I/O exists only in `download.sh` and `discover.py`, via curl. No credentials appear in any script. `selftest.py` passes.
- **Bytes:**
  - A from-scratch `struct.unpack('>h')` decode of the raw DQ pieces for three files (2009, 2016, 2020, both chips) equals the emitted `'<H'` samples exactly; min 0.
  - The decoded headers confirm DQ/BITPIX 16/4096x2051/no BZERO, plus CAL_VER 3.8.0, CRCORR=OMIT and SUBARRAY=F.
  - Static BPIXTAB bits (4, 512) have constant per-chip counts across all 24 exposures. Hot-pixel (16/32) and charge-trap (1024) counts rise monotonically with year. CR bit 4096 varies per exposure.
  - Structure: 3-7 full-height bad columns of bit 4 per chip, and 83-88% of CR pixels have a horizontally adjacent CR pixel.
  - Width: the high byte is nonzero in 1.2-3.7% of pixels. That carries the flags 256-4096, so the 16-bit width is native and not hollow.
- **Near-duplicates:** share of the nonzero union that differs:

  | Pair | Differs |
  |---|---|
  | 2020 pair, 3 days apart | 38% |
  | 2009 pair | 66.5% |
  | 2009 vs 2020 | 95% |
  | chip 1 vs chip 2 of one exposure | 99.5% |

  No near-duplicates and no symmetric sibling clones.
- **Novelty:** the repo `novelty.py` crashes on another recipe's URL. A patched copy run under `/tmp` found the following:
  - No HST/WFC3 recipe locally, in the registry, or downstream.
  - The stpubdata host is shared only with the GALEX and JWST recipes, which use different instruments and files.
  - The measurement type is shared with the PS1 (u16) and JWST (u32) DQ families.
  - Labelled `new_content_same_modality`.
- **Rights:** the judge fetched the MAST data-use page live and confirmed the CC0 / public-domain sentence and the exception list. The download log shows `evidence_ok`. `sources.tsv` holds only astronomical target names; no personal data.
- **Residual risks, documented in the README:**
  - MAST may delete pinned object versions after reprocessing; `download.sh` then fails loudly and `discover.sh` must be re-run.
  - The 2019-2020 picks are slightly biased by skipping files still at 3.7.3.
  - 4 of 24 exposures have a small post-flash (4-10 e-), which does not change DQ semantics.
