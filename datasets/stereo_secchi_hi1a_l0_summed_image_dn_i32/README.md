# STEREO-A SECCHI HI-1 Level-0 Onboard-Summed Science Images (int32)

109 complete 1024 x 1024 synoptic science images from the HI-1 heliospheric imager on
STEREO-Ahead (SECCHI suite), one per target day between 2007-05 and 2026-11, from the NASA
STEREO Science Center Level-0 FITS archive. Each image is the onboard sum of 30 exposures,
archived as BITPIX 32 (BZERO 0), i.e. native signed 32-bit DN. Each image becomes one
row-major little-endian int32 sample of 4,194,304 bytes.

- Source: https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/hi_1/<YYYYMMDD>/<YYYYMMDD_HHMMSS>_s4h1A.fts
- License: CC0-1.0, under the NASA science data license (https://science.data.nasa.gov/about/license):
  "Unless the data file is marked with a restrictive notice or license, data that is provided
  from a NASA-led mission including observations, engineering, calibration, and auxiliary data
  are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
  STEREO is a NASA Solar Terrestrial Probes mission, and the FITS headers carry no restrictive
  notice. `download.sh` re-checks that sentence. The citation is in the manifest
  (Howard et al. 2008; Eyles et al. 2009).
- Scope: 109 frames from 19 calendar years (2007-2014, 2016-2026), 114,294,784 values,
  457,179,136 primary bytes (461,661,120 bytes downloaded, plus the license page).

## What the values are

HI-1 is a wide-angle, externally baffled white-light camera. Its 20 deg field of view is
centred about 14 deg from the Sun (elongation about 4-24 deg), with a 630-730 nm passband.
A frame shows:

- the F-corona (zodiacal light), which dominates the brightness and falls steeply with
  elongation;
- the much fainter K-corona and solar-wind structures, plus CMEs when present;
- the star field and the Milky Way;
- planets, often saturated, with bleed columns.

An `s4h1A` file with `SEB_PROG = 'SERIES'` is the synoptic HI-1 science product, written every
40 minutes. The onboard image-processing program (`IP_00_19`) is the same on every pinned
frame:

| IP code | step |
|---|---|
| 41 | use SSR1 APID |
| 128 | IP_CRS25 (cosmic-ray scrub parameters) |
| 31 | cosmic-ray scrub (2 image): each new exposure is compared with the previous one |
| 34 | add image to the HI-1 summing buffer (`N_IMAGES = 30` exposures of 40 s, 2x2 IP binning, `IPSUM = 2`) |
| 37 | use the HI-1 summing buffer as output |
| 113 | HI cosmic report (`COSMICS` header value) |
| 121 | IP_32LO (32-bit output) |
| 7 | Rice compression (`COMPRSSN = 7`, lossless, `COMPFACT` about 1.3) |
| 41 37 120 129 7 | second output chain (another product from the same buffer; not this file's pixels) |

One output pixel is therefore the sum of 30 x 4 CCD pixels of a 14-bit camera, after
cosmic-ray scrubbing. Rice is lossless, so the archived DN are exactly the onboard sums. Every
pinned header reports `DATAMIN = 30`. In the decoded probe frames that value occurs on a
single pixel, and the bulk of the frame lies at about 1e4-2e5 DN. `DATAMAX` is
1.33e6-1.88e6 (saturated stars and planets near 1.88e6), and about 30% of the pixels are
>= 65536, so the upper bytes of the int32 carry real signal. This is not a u16 stored wide.

## Regime and selection

The regime is checked in `scripts/hi1fits.py` (discover, download, build) and again by the
independent reader in `scripts/verify.py`:
BITPIX 32, 1024 x 1024, BZERO 0, BSCALE 1, BLANK 0, OBSRVTRY STEREO_A, DETECTOR HI1,
SEB_PROG SERIES, N_IMAGES 30, IPSUM 2, SUMMED 2, CCDSUM 1, EXPTIME 1199-1201 s, COMPRSSN 7,
RECTIFY T, GAINMODE HIGH, BUNIT DN, DATAZER <= 52,428 (5% of the pixels), the IP program
above, and a file layout of header + data + zero padding + exactly one 30-row ASCII TABLE HDU
(per-exposure metadata; validated, not emitted).

Selection rule (`scripts/discover.py`, run by `discover.sh`, pinned in `sources.tsv`):

- Target days are the 1st of January, March, May, July, September and November, from
  2007-03-01 to 2026-11-01. Days from 2014-09-01 to 2015-11-01 are excluded: that is the
  STEREO-A superior solar conjunction (2014-08-20 to 2015-11-17), when telemetry was
  reduced.
- For each day, the per-day listing is read and the `*_s4h1A.fts` files are taken in time
  order. At most 6 are probed: a Range GET of the header (the Content-Range gives the total
  size), and a second Range GET of the bytes after the image for the first frame that passes.
  The first frame that passes is pinned.
- `sources.tsv` records the URL, size, Last-Modified, DATE-OBS, primary header length and
  header SHA-256.
- The archive publishes no checksums. `download.sh` records each full-file SHA-256 in
  `downloads/<id>/download_plan.tsv`, and build and verify require it.

Outcome over the 111 target days:

| outcome | days |
|---|---|
| pinned | 109: 2007 (4), 2008-2013 (6 each), 2014 (4), 2016-2023 (6 each), 2024 (5), 2025-2026 (6 each) |
| skipped, 2007-03-01 | commissioning program: `N_IMAGES = 25`, EXPTIME 600 s, IP `41 128 31 114 37 113 7` (all 6 probed frames) |
| skipped, 2024-07-01 | campaign day: `N_IMAGES = 15`, EXPTIME 600 s (all 6 probed frames) |

- On 2013-07-01 and 2018-03-01, the first frame used IP 114 ("Filtered_Add_hi_sumBuf1")
  instead of 34. That is a different summing algorithm, so the frame was rejected and the
  next frame (40 minutes later) was pinned.
- Every pinned header is 20,160 bytes. File sizes are 4,230,720 bytes (2007-05 to 2010-11) or
  4,236,480 bytes. The difference is only in the ASCII table extension; the image is always
  4,194,304 bytes.
- All 109 pinned frames have `NMISSING = 0` and `DATAZER = 0`.

The candidate card and screener asked for 80-110 frames and at most about 450 MB. The rule
gives 457 MB, slightly over the 450 MB soft target and well under the 1 GB cap. The cadence
(every 2 months, no thinning) was kept so that the whole mission is sampled evenly, including
the post-2023 era when STEREO-A is near Earth again.

## Missing values

Zero is the FITS `BLANK` value: pixels of telemetry blocks lost on the ground. As the
screener asked, such pixels are kept as source values, not masked. A frame is off-regime only
when more than 5% of its pixels are zero (header `DATAZER` > 52,428, a frame dominated by
dropouts). Build and verify recount the zeros, require the count to equal `DATAZER` and to
stay at or below 52,428, and record `count_0` and `zero_fraction` per frame in the index. In
the realized selection no frame has any zero pixel. Negative values and values above
1,965,960 (30 x 4 x 16383) are fatal.

## Conversion

The primary header is parsed to END. Then 1024 x 1024 big-endian int32 values are read
(BZERO 0, BSCALE 1, so the stored integer is the DN) and written as little-endian int32 in
FITS order (column fastest). There is no cropping, rotation, scaling or masking. `RECTIFY = T`
means the L0 pipeline has already rotated the image into the archived orientation.

## Scripts

- `discover.sh` / `scripts/discover.py`: re-derive `sources.tsv` (6 parallel curl workers,
  cached probes). Not run by `download.sh`.
- `download.sh`: license check, then for each frame a resumable curl (`-C -`, `--retry 10
  --retry-delay 10 --retry-all-errors`, `--speed-limit 1024 --speed-time 120`, no `--max-time`,
  an outer loop for TLS resets), then the size, header-hash, regime and layout checks
  (`scripts/hi1fits.py check-file`). It ends by writing the download plan with SHA-256.
- `build.sh`: `scripts/selftest.py` (synthetic FITS: both readers, both decoders, the
  zero-policy edge cases, 13 regime rejections), then `scripts/build.py`.
- `verify.sh`: `scripts/verify.py`. It uses an independent reader, an array byteswap decode
  plus struct arithmetic on every 97th row, a full byte comparison, and statistics recomputed
  from the stored int32. It also checks the index, pins, plan and manifest totals.

## Novelty and caveats

- Nearest local families: `stereo_secchi_cor2a_l0_coronagraph_frames_u16` (same archive;
  a different instrument, uint16, ICER-lossy, unsummed) and `psp_wispr_inner_l1_binned_dn_i32`
  (another onboard-summed heliospheric imager, i32; but an APS detector, 5-image sums, L1).
- An early Strict v2 gate (`zlsim.py gate`) on 3 decoded frames (2010, 2023, 2025) returned
  STRONG: nearest family fdist 0.45 (an HPRC read-length u32 family), production gap -14%.
  WISPR was not among the nearest neighbours. Full-output run (109 frames, 2026-12-22): verdict
  OK. The nearest family is `hprc_ont_r1041_ul_dorado_read_length_u32` at fdist 0.383, then
  digitraffic vehicle time gaps (0.442) and CMS day supply (0.469). Best ratio 2.91 with
  `zl.delta_int`, production geomean 2.66 (gap -6.2%). No clone, fill or interleave warnings.
- Every frame has exactly one pixel at DN 30, which equals header DATAMIN. It is kept as a
  source value. Saturated stars and planets reach about 1.88e6 DN, near the 30 x 4 x 16383
  ceiling. In some frames the saturation value is the most common value, but it covers at most
  0.09% of the frame.
- These are Level-0 DN, not calibrated brightness. The F-corona gradient, stray light and
  vignetting are included.
- Frames are spaced 2 months apart, so consecutive samples are not a movie sequence. Spacecraft
  roll and the Sun-spacecraft distance change over the mission; images keep their archived
  orientation.
- Homogeneity holds by construction: one instrument and spacecraft, one onboard program,
  exposure count, binning, compression and unit. No HI-2 or HI-1B sibling is included.
