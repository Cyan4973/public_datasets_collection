# JWST NIRCam LW i2d CON drizzle-context bitmask int32 development

## Outcome

Accepted `mast_jwst_nircam_lw_i2d_context_bitmask_i32` after one repair cycle.

The family holds the per-pixel **drizzle context words** of JWST NIRCam long-wave Level-3 resampled mosaics (`*_i2d.fits`, `CON` extension, written by the STScI `calwebb_image3` resample step). For every output pixel, bit *k* is set when input calibrated exposure *k* (the *k*-th `HDRTAB` row) contributed flux there.

It is an input-provenance coverage mask. That makes it a different quantity from the detector-quality bitfields already in the corpus: the JWST SW `rate` DQ u32, HST WFC3 FLT DQ u16, SPHEREx FLAGS u32 and PS1 warp mask u16.

The first submission was sent back for repair. Several mosaics shared one NIRCam dither template, and their CON planes were near-copies (aligned word equality 0.969–0.993). The repair:
- added a dither-template key (n_inputs, PATTTYPE, PRIDTPTS, NUMDTHPT, SUBPXPAT, SUBPXPTS, SMGRDPAT, EXPRIPAR) to discover and verify;
- added a band near-duplicate pre-check to discover;
- added a fatal whole-plane near-duplicate guard (≥ 0.95) to verify;
- stopped caching transient curl failures as rejections;
- extended the deterministic walk over all 473 programs, which yielded 19 accepts.

## Source and rights

- Source: the MAST public bucket `https://stpubdata.s3.amazonaws.com/jwst/public/` (AWS Open Data, anonymous, not requester-pays).
- Discovery: `Mast.Caom.Filtered` (JWST, NIRCAM/IMAGE, PUBLIC, calib_level 3) returned 20,003 observations, of which 4,819 are observation-level LW full-frame products in 473 programs.
- Pins: each object is pinned by S3 `versionId`, ETag, object size, HDU layout, a header-pieces SHA-256 and a CON-bytes SHA-256 (19/19 rows in `sources.tsv`).
- License: public domain / CC0 under the MAST Data Use Policy (https://archive.stsci.edu/publishing/data-use): "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use." The page names three exceptions: exclusive-access data, community HLSPs (CC BY 4.0) and DSS/GSC. None applies to public JWST mission pipeline L3 products. The rights chain is the same as for the accepted `mast_jwst_nircam_sw_rate_dq_flag_word_u32`.

## Shape and conversion

- **Natural record:** the CON image HDU (plane 0, `NAXIS3 = 1`) of one observation-level i2d mosaic, i.e. one observation × one LW filter.
- **Header walk:** HDU headers are range-read and walked by `EXTNAME`. Each next header offset is the header offset + header length + `|BITPIX|/8·∏NAXISi`, padded to 2,880.
- **Data read:** exactly `NAXIS1·NAXIS2·4` bytes of big-endian two's-complement int32 are range-read. Every reply must be HTTP 206 with the exact Content-Range, the pinned ETag and the pinned versionId.
- **Output:** the words are byte-swapped and written as little-endian int32, row-major `[NAXIS2][NAXIS1]`. There is no remap, no unsigned reinterpretation, no cropping and no tiling.
- **Selection rules:** CON BITPIX 32, no BZERO/BSCALE/BLANK; 17–32 inputs, so every plane's max word is above 0xFFFF and the record is a single plane; `MODULE = MULTIPLE`; CON plane ≤ 50 MB (larger mosaics are skipped, not tiled); one mosaic per program; a unique dither-template key; no same-input-count pair at ≥ 0.95 aligned word equality.
- **Excluded regimes:** NIRCam SW (8 detectors, multi-plane CON), MIRI, single-module mosaics, association-level mosaics, and subarray, grism and coronagraph products.

## Accepted output

- Series: `nircam_lw_i2d_con_context_bitmask_i32` (primary, native int32, little-endian)
- Samples: 19 (programs 01073, 01180, 01208, 01210, 01234, 01283, 01286, 01685, 01764, 01939, 01963, 01995, 02640, 02736, 02918, 03435, 03859, 07583, 12761)
- Primary values: 209,340,218
- Primary bytes: 837,360,872
- Sample size: minimum 10,252,662, median 10,962,169, maximum 12,487,206 values (about 4,870–5,660 × 2,100–2,350)
- Input counts: 18 ×5, 20 ×2, 22 ×1, 24 ×7, 30 ×1, 32 ×3
- Filters: F277W 6, F356W 4, F250M 3, F322W2 3 (2 with F323N), F300M/F410M/F430M 1 each
- Observation dates: 2022-05-13 to 2026-06-26, all CAL_VER 3.0.0, SDP 2026_2a, CRDS jwst_1584.pmap
- Zero fraction: 0.0309–0.1812 per plane; single most common word 0.194–0.408; no fill warnings
- Distinct words per plane: 189–2,174
- Signed range: the three 32-input planes reach −2147483648 (bit 31 set natively); the others span 0 to 2^n−1
- Transfer: 839,155,112 bytes (CON planes plus 1,794,240 bytes of headers), against 5,867,717,760 bytes of full mosaics
- Strict v2: OK. Nearest is `tr_train:coco_panoptic_segment_id_u32` at fdist 0.2452, d_bf 0.135, c_top3 0.136, gap −8.69%. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it; it exited 0 in 57 s. It byte-compares all 19 samples with an independent decoder (verify.py does not import the build modules) and checks index stats, template uniqueness, the near-duplicate guard (worst pair jw01208/jw01685 at 0.9441 < 0.95) and the manifest totals. build and verify make no network calls.
- **Bytes:** I parsed the CON headers of jw03435, jw02918 and jw01995 myself: BITPIX 32, NAXIS 3, NAXIS3 1, PCOUNT 0, GCOUNT 1, no scaling cards. HDRTAB NAXIS2 equals n_inputs. A struct `>i` read of con.bin matched `<i` of the sample at every 997th word with 0 mismatches.
- **Value structure:** I computed this on jw01283, jw12761, jw01073 and jw02736. The bit union equals 2^n−1, the popcount peaks at n/2 (one LW module per pixel), and median runs per row range from 40 to 128, including scattered per-exposure dropout pixels.
- **Near-duplicate recheck:** excluding each plane's top three words, partial-pixel word equality is about 0 for the high-scoring pairs (jw01208/jw01685, jw01180/jw02640, jw01286/jw12761, jw01073/jw02918). The highest is jw01939/jw01963 at 0.66 over 17.6% of covered pixels: same INTRAMODULEBOX 4×3 structure, different subpixel pattern and filter. Before the repair, same-template copies measured 0.89–0.96.
- **jw01234/jw03435:** a bit-order-invariant partition metric reads 0.99 for this pair. I checked their runs: they share the FULLBOX primary layout, but their partial-coverage words differ (0x555000 vs 0x550000) and their dropouts fall in different places, so they are not relabeled copies.
- **Rights:** I read the downloaded MAST policy page; the CC0 sentence and the exception list match the claim. No credentials appear in any script.
- **Novelty:** `novelty.py --terms` found no i2d/context/CON family locally, in staging, in the registry, in the ledger or downstream. `--url` crashed on an unrelated malformed URL elsewhere in the corpus, so I grepped manifests for stpubdata by hand: those recipes use different files (rate, uncal, flt, GALEX, TESS). `--type/--instrument` returned 0 matches.
- **Residual caveats:** the material is very compressible bookkeeping (best_bf ≈ 320×), and 15 of the 19 planes use at most 24 bits. Every plane exceeds 0xFFFF and the width is native, so it is not hollow. The bitfield-raster precedents (JWST and HST DQ, SPHEREx FLAGS, GOES PQI, HMI info_map) were accepted with far higher single-value fill.
