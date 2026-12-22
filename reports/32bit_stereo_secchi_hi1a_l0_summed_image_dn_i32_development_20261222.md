# STEREO-A SECCHI HI-1 L0 summed-image int32: development

## Outcome

Accepted `stereo_secchi_hi1a_l0_summed_image_dn_i32`: 109 whole 1024x1024 native int32 frames from the STEREO-Ahead SECCHI HI-1 heliospheric imager, taken from the NASA STEREO Science Center Level-0 archive. Each frame is the onboard sum of 30 exposures, stored in raw detector counts (DN).

This is new content in an existing modality, not a new modality:

- The 32-bit corpus already holds raw space-detector frames, including another summed heliospheric imager (`psp_wispr_inner_l1_binned_dn_i32`), Kepler full frames and TESS pixel files.
- The accepted `stereo_secchi_cor2a_l0_coronagraph_frames_u16` comes from the same archive, but it is a different instrument (COR2), uses different files, is 16-bit with lossy ICER compression, and is not summed.

## Source and rights

- Source: `https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/hi_1/<YYYYMMDD>/<YYYYMMDD_HHMMSS>_s4h1A.fts`.
- 109 files are pinned in `sources.tsv` by URL, size, Last-Modified, DATE-OBS, header length and header SHA-256.
- `download.sh` records a SHA-256 for each whole file, and build and verify require it.
- Source bytes: 461,661,120.
- License: CC0-1.0 under NASA's science data license (https://science.data.nasa.gov/about/license): "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
  - STEREO is a NASA Solar Terrestrial Probes mission.
  - The FITS headers carry no license or restriction card.
  - The accepted COR2 recipe from the same archive uses the same basis.
  - `download.sh` re-checks the sentence on every run and fails if it disappears.
- No credentials and no personal data.

## Shape and conversion

- One natural record per sample: the primary HDU image of one s4h1A FITS file (BITPIX 32, BZERO 0, BSCALE 1, BLANK 0, BUNIT DN), so the stored integer is the DN value.
- Conversion: parse the primary header to END (20,160 bytes on every file), read 1,048,576 big-endian int32 values, byte-swap to little-endian, and keep FITS order (column fastest). No cropping, scaling or masking. The 30-row ASCII TABLE extension is validated but not emitted.
- The regime is enforced in download, build and an independent verify reader:
  - SEB_PROG SERIES, N_IMAGES 30, IPSUM 2, SUMMED 2, CCDSUM 1, EXPTIME between 1199 and 1201 s.
  - COMPRSSN 7. The header comment reads "Rice Compression", i.e. lossless; COMPFACT is about 1.26.
  - GAINMODE HIGH and the fixed onboard IP program `41 128 31 34 37 113 121 7 41 37 120 129 7`.
  - Frames using IP 114 (an alternative summing step) are rejected.
- Selection: the first qualifying frame on the 1st of each odd month, 2007-05 to 2026-11, skipping the 2014-09 to 2015-11 superior conjunction. 109 of 111 target days are realized. 2007-03-01 (commissioning, 25-image program) and 2024-07-01 (15-image campaign) have no qualifying frame and are skipped, not padded.
- Orientation: 46 frames, 2016-01 to 2023-07, are stored rotated 180°, matching STEREO-A's roll after the conjunction. They are kept in archived orientation. It is the same quantity, unit and generation process, so this is not a regime change.

## Accepted output

- Samples: 109.
  - Per year: 2007: 4; 2008-2013: 6 each; 2014: 4; 2016-2023: 6 each; 2024: 5; 2025-2026: 6 each.
  - That is 19 calendar years.
- Primary values: 114,294,784.
- Primary bytes: 457,179,136 (4,194,304 per sample).
- Value range: 30 to 1,883,880 (about 21 bits). 30.6% of pixels are >= 65536 on average.
- Distinct values per frame: at least 224,779.
- Most common value per frame: at most 0.0924% of the frame.
- Zero (BLANK) pixels: none in any frame. All frames have DATAZER 0 and NMISSING 0.
- Header DATAMIN/DATAMAX match the decoded values on 109 of 109 frames.
- Strict v2: verdict OK.
  - Nearest family: `hprc_ont_r1041_ul_dorado_read_length_u32` (fdist 0.383, d_bf 0.49, c_top3 0.51).
  - Best ratio 2.91 with `zl.delta_int`; the production model is 6.2% worse than that.
  - No redundant-series, sibling, fill or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/stereo_secchi_hi1a_l0_summed_image_dn_i32`: PASS, no warnings.
- I ran `bash staging/.../verify.sh`: "verify ok: samples=109 bytes=457179136 years=19". It decodes independently and byte-compares every sample.
- The build path (`build.sh`, `build.py`, `selftest.py`, `hi1fits.py`) makes no network calls. No credential-like strings appear in the recipe.
- The driver's download log shows all 109 frames fetched and validated.
- Bytes, checked with stdlib Python on 7 frames from 2007 to 2026:
  - Quantiles run from about 9e3 (0.1%) through about 3.9e4 (median) to about 1.1e6 (99.9%).
  - Column means rise from about 15k to about 370k DN, which is the F-corona elongation gradient.
  - The low byte is uniform and odd/even values split 50/50, so the data is not widened or quantized.
  - The single DN-30 pixel sits at a fixed detector position and equals DATAMIN.
- Across all 109 frames, neighbouring frames share at most 0.07% identical pixels (mean 0.01%). The median relative difference between neighbours is 5%. No near-duplicates.
- I dumped a 2020 header myself. It confirms BITPIX 32, BZERO 0, BSCALE 1, BUNIT DN, COMPRSSN 7 "Rice Compression", N_IMAGES 30, IPSUM 2, and no restrictive notice.
- I fetched the NASA license page myself and the CC0 sentence is present.
- Novelty:
  - `novelty.py --url` crashed (`ValueError: Invalid IPv6 URL`) on a malformed URL in another corpus recipe, not on this candidate's input. I re-ran it via a `/tmp` wrapper that skips unparseable corpus URLs. The repository was not changed, but the tool needs a fix.
  - The source URL matches the same host only, through COR2 (u16) and IMPACT/MAG (f32), which use different files.
  - `--type/--instrument/--archive` return 0 families each.
  - The vocabulary shows 32-bit raw_space_frame families (WISPR, Kepler FFI, TESS TPF), hence `new_content_same_modality`.
