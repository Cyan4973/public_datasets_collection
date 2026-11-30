# TESS SPOC target-pixel RAW_CNTS int32 development

## Outcome

Accepted `mast_tess_spoc_tpf_raw_cnts_i32`: uncalibrated raw CCD pixel counts from 24 public TESS sector-40 SPOC 2-minute target pixel files (TPFs). Each sample is one target-sector file's `RAW_CNTS` cube.

This family is distinct from the accepted `nasa_tess_lightcurves_f32`, which holds calibrated, detrended 1-D PDCSAP float flux from separate `*_lc.fits` products. This recipe takes the `*_tp.fits` products and keeps the onboard co-added integer counts of an 11x11 pixel stamp per cadence, before any bias, smear, flat or gain calibration.

## Source and rights

- Source: MAST TESS archive, sector 40 bulk listing `tesscurl_sector_40_tp.sh` (20,000 2-min TPFs). Files are fetched through `https://mast.stsci.edu/api/v0.1/Download/file/?uri=mast:TESS/product/<file>`, which redirects to the public `stpubdata` S3 bucket.
- Pinned selection: 24 files, each 49,754,880 bytes, 1,194,117,120 bytes in total, with per-file MD5 (S3 ETag) in `selection.tsv` and SHA-256 recorded in the download inventory.
- Version: SPOC `spoc-5.0.40-20210812`, data release 57, observations 2021-06-25 to 2021-07-23.
- License: CC0-1.0. The NASA science data license page states that, unless a data file is marked with a restrictive notice or license, data from a NASA-led mission "including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." TPF headers (ORIGIN `NASA/Ames`, TELESCOP `TESS`) carry no restrictive notice. `download.sh` re-fetches the page and requires both phrases.

## Shape and conversion

- Natural record: one complete target-sector TPF. A sample is the little-endian int32 cube `[valid_cadence, 11, 11]` in stored FITS stamp order.
- Decode: pure standard-library FITS parsing. The `RAW_CNTS` byte offset (16) is derived by summing the header TFORM widths: TIME D, TIMECORR E, CADENCENO J. Column format is `121J`, TDIM `(11,11)`, TNULL `-1`, unit `count`.
- Big-endian values are converted to little-endian. Nothing is rescaled, the pedestal is not removed, and no level-index mapping is applied.
- Values sit on the spacecraft's square-root requantization ladder. Level spacing runs from about 8 counts at the ~2.1e5 pedestal to about 370 at 1.2e6, so a file realizes 345 to 2,803 distinct levels (4,080 across all files). The int32 width is native, and every value exceeds 2^16.
- Missing values: one mid-sector downlink gap (rows 9,901–10,566, 666 cadences, identical in every file) has `RAW_CNTS = -1` in all pixels, TIME NaN and QUALITY 8. These rows are dropped (3.28% of source rows). Rows with other QUALITY flags but real counts are kept (1,755 of 471,432). There were no partial-null rows.
- Homogeneity: one sector, one pipeline version, one stamp geometry, and identical co-add parameters in every header (NUM_FRM 60, NREADOUT 48, INT_TIME 1.98 s). Bright-star TPFs with larger stamps, 20-s products and FFI cutouts are excluded.

## Accepted output

- Source TPFs: 24 (4 cameras, 11 camera/CCD combinations, TESS magnitude 8.3–16.8)
- Source rows: 487,416; kept: 471,432; fill rows dropped: 15,984; partial-null rows: 0
- Primary samples: 24
- Primary values: 57,043,272
- Primary bytes: 228,173,088
- Values per sample: 2,376,803 (19,643 cadences × 121), so min = median = max
- Value range: 210,060 to 1,313,689 counts
- Aggregate SHA-256 of samples concatenated in path order: `7dc8c7bc59212241624b2b252da5d60ea2640edd34c0d8859fad6d983d79834b`
- Download-to-output ratio: about 19% (no source-side column projection)

## Judge checks

- `gate.py staging/mast_tess_spoc_tpf_raw_cnts_i32`: PASS, no warnings.
- `verify.sh`, run by the judge: 24 samples verified. It re-decodes each row independently with per-row `struct`, compares bytes, index and stats, and checks that every fill row has TIME NaN.
- Header layout: parsed one TPF header independently. TTYPE/TFORM confirm RAW_CNTS at offset 16, QUALITY at offset 2436, and no restrictive or copyright cards.
- Decode: 800 random rows from 4 files decoded straight from the FITS with `struct` matched the sample bytes exactly. The fill block (rows 9,901–10,566, QUALITY 8, TIME NaN) was confirmed in each.
- Values and bytes: per-file min, p01, median, p99 and max, order-0 entropy (7.1–9.7 bits) and byte-lane entropies. The top byte is always 0 and the third byte holds the near-constant pedestal. The largest single-value share in any file is 2.24%.
- Ladder: across the union of levels, gap² / (v − 205,000) clusters at 0.12–0.14, one square-root table shared by all files. This is native instrument encoding, not a remap.
- Structure: mean stamps show the target PSF centred at stamp (5,5), and per-pixel time series show shot-noise scatter.
- Homogeneity: PROCVER, DATA_REL, NUM_FRM, NREADOUT, INT_TIME, FRAMETIM, TIMEDEL and DEADC are identical in all 24 headers.
- Duplicates: all per-sample SHA-256 digests differ, and no 500-cadence pixel series appears in two samples, so stamps do not overlap.
- Rights: read the captured license page text myself. No credential patterns appear in any script.
- Novelty: ran `novelty.py --url` on the MAST download path and the bulk script, `--terms` (tess, RAW_CNTS, target pixel, tpf, spoc, kepler), `--vocabulary`, and `--type raw_space_frame`. The only TESS material anywhere is PDCSAP float flux (local and downstream). Driver zlsim breadth is OK, with the nearest family `ooni_probe_asn_u32` at 0.0646.
- Noted but acceptable: an effective alphabet of about 12 bits inside int32 words (instrument requantization), a single sector with a shared timeline across samples, and 24 samples where the source offers more. The volume is already 2× the downstream subsample, and each extra sample costs 50 MB of download for 9.5 MB kept.
