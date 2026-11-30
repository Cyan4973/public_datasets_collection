# STEREO-A SECCHI COR2 Level-0 Coronagraph Frames (uint16)

45 complete full-resolution (2048 x 2048) total-brightness images from the COR2 white-light
coronagraph on STEREO-Ahead (SECCHI suite), one per target day between 2008 and 2026, from
the NASA STEREO Science Center Level-0 FITS archive. The archive stores each image as
BITPIX 16 + BZERO 32768, i.e. native unsigned 16-bit DN. Each image becomes one row-major
little-endian uint16 sample of 8,388,608 bytes.

- Source: https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/cor2/<YYYYMMDD>/<YYYYMMDD_HHMMSS>_d4c2A.fts
- License: CC0-1.0, under the NASA science data license (https://science.data.nasa.gov/about/license):
  "Unless the data file is marked with a restrictive notice or license, data that is provided
  from a NASA-led mission including observations, engineering, calibration, and auxiliary data
  are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
  STEREO is a NASA Solar Terrestrial Probes mission, and the FITS headers carry no restrictive
  notice. `download.sh` re-checks that sentence. The page asks users to cite the source; see
  the manifest citation (Howard et al. 2008, SECCHI).
- Scope: 45 frames from 17 calendar years (2008-2026), 188,743,680 values, 377,487,360 primary bytes
  (379,134,720 bytes downloaded, plus a 72 KB license page).

## What the values are

COR2 is an externally occulted Lyot coronagraph. Its field of view covers about 2.5-15 solar
radii, with 14.7 arcsec pixels and a 650-750 nm passband. Each frame is a dark occulter disk
surrounded by Thomson-scattered K-corona plus F-corona, with a steep radial brightness
gradient, streamers, CMEs when present, stars, planets and cosmic-ray hits, and dark corners
outside the circular field stop. A `d4` file with `SEB_PROG = 'DOUBLE'` and `POLAR = 1001` is
the onboard sum of the polarizer 0 deg and 90 deg exposures (total brightness).

The onboard image-processing program for these frames (2008-2026) is fixed:

| IP code | step |
|---|---|
| 41 | use SSR1 APID |
| (60) | tag as saved image 4, 2008-2009 only; bookkeeping, no pixel effect |
| 61, 62 | add saved images 0 and 1 to the current image (`N_IMAGES = 3`) |
| 71, 72 | release saved images |
| 76 | IP trim |
| 130 | clip at 10485 DN above bias |
| 93 | ICER3 wavelet compression (`COMPRSSN = 93`, `COMPFACT` about 14) |

The values include the CCD bias (`BIASMEAN` about 2058-2066 DN, `OFFSET = 600`), so frames span
roughly 2030-12590 DN. ICER divides the image by 2 onboard, and the ground pipeline
(`scc_icerdiv2.pro`, `DIV2CORR = T`) multiplies back. Every stored value is therefore even.
That lattice is a property of the archived product, so it is kept, and build and verify
require it (any odd value fails the build).

## Regime and selection

The regime is checked in `scripts/sccfits.py` (download, build) and again by the independent
reader in `scripts/verify.py`:
BITPIX 16, 2048 x 2048, BZERO 32768, BSCALE 1, OBSRVTRY STEREO_A, DETECTOR COR2,
SEB_PROG DOUBLE, POLAR 1001, N_IMAGES 3, SUMMED = IPSUM = CCDSUM = 1, COMPRSSN 93, NMISSING 0,
DATAZER 0, DIV2CORR T, RECTIFY T, GAINMODE HIGH, OFFSET 600, BIASMEAN 2000-2100, and the IP
program above.

What the header survey (one frame per year, 2007-2026) showed and what was excluded:

- 2007: `N_IMAGES = 1`, a different program (`41 76 1 93`: explicit onboard divide by 2),
  bias about 686 DN and saturation near 16396 DN (`DATASAT` about 2000). This is a different
  value regime, so 2007 is excluded and target days start in 2008.
- Some days use ICER6 (`COMPRSSN = 96`, `COMPFACT` about 41; seen on 2013-05-15 and
  2015-12-15). That is a different compression regime, so those frames are rejected. A day
  is kept only if one of its first 8 listed d4 frames is ICER3.
- STEREO-A solar-conjunction gap: no 8.0M d4 frame on 2014-09-15, 2014-10-15, 2015-01-15
  or 2015-09-15, and no day directory for 2015-05-15. These days are skipped, not padded.
- 2017 and later headers are 23,040 bytes long (20,160 before). The data layout is the same.
- Every file ends with one ASCII TABLE extension (3 rows of per-exposure metadata:
  DELTATIME, EXPTIME, POLAR, ...). This is why the file is 8,426,880 bytes rather than
  header + data. It is validated (exactly one TABLE HDU, zero data padding) and not emitted.

Selection rule (`scripts/discover.py`, run by `discover.sh`, pinned in `sources.tsv`): target
days are the 15th of January, May and September of 2008-2026. For each day, the per-day
listing is read, the `*_d4c2A.fts` files listed at `8.0M` are taken in time order, and the
first one (at most 8 probed by Range GETs of the header and of the extension tail) that
passes the regime is pinned. `sources.tsv` records the URL, size (Content-Range total),
Last-Modified, DATE-OBS, primary header length and header SHA-256. The archive publishes no
checksums, so `download.sh` records each full-file SHA-256 in
`downloads/<id>/download_plan.tsv`, and build and verify require it.

Outcome of the rule over the 57 target days (2008-2026, three per year):

| outcome | days |
|---|---|
| pinned | 45: 2008-2012 (all 15), 2014-05, 2016-05, 2016-09, 2017-2020 (all 12), 2021-05, 2021-09, 2022-2024 (all 9), 2025-01, 2025-05, 2026-01, 2026-05 |
| ICER6 only (first 8 frames all `COMPRSSN = 96`) | 5: 2013-01, 2013-05, 2013-09, 2014-01, 2016-01 |
| conjunction gap (no 8.0M d4 frame, or no day directory) | 4: 2014-09, 2015-01, 2015-05, 2015-09 |
| no day directory in the archive (HTTP 404, re-checked) | 2: 2025-09-15, 2026-09-15 |
| first 8 frames all `DATAZER > 0` (5-minute high-cadence campaign day, 189 frames) | 1: 2021-01 |

2013 is missing entirely: every probed frame that year is ICER6. Per year the pinned count
is 3, except 2014 (1), 2016 (2), 2021 (2), 2025 (2) and 2026 (2). File sizes are 8,421,120
(2008 to 2010-05), 8,424,000 (2010-09 to 2016) and 8,426,880 bytes (2017 on). They differ only
in header length and extension size; the image data is always 8,388,608 bytes.

## "Error in Status1 location detected in idecomp"

From 2021 on, every surveyed header carries this decompressor COMMENT, where earlier files say
`ICER_DIV2_FLAG detected in idecomp`. It does not signal missing data: those frames still
report `NMISSING = 0` (out of 32 segments) and `DATAZER = 0`, `DIV2CORR = T`, and the same
bias floor (DATAMIN 2048-2052) and clip ceiling (DATAMAX 12564-12566) as the 2008-2020 frames.
If the factor-2 correction had been skipped, values would sit near 1024-6283, and the
1900..16383 range check together with the even-lattice check would fail the build.
Policy: these frames are kept, and the flag is recorded per frame as
`idecomp_status1_warning` in the index. Without them the family could not reach past 2020.

## Conversion

The primary header is parsed to END. Then 2048 x 2048 big-endian int16 values are read and
BZERO = 32768 is added (equivalently, bit 15 is flipped). The result is written as
little-endian uint16 in FITS order (column fastest). There is no cropping, rotation, scaling
or masking. `RECTIFY = T`: the L0 archive has already rotated the image to solar north up.
That is the archived orientation.

## Scripts

- `discover.sh` / `scripts/discover.py`: re-derive `sources.tsv`. Not run by `download.sh`.
- `download.sh`: license check, then a resumable curl per frame (`-C -`, retries,
  `--speed-limit 1024 --speed-time 120`, no `--max-time`), then the size, header-hash,
  regime and layout checks (`scripts/sccfits.py check-file`), then the download plan with SHA-256.
- `build.sh`: `scripts/selftest.py` (synthetic FITS: both readers, both decoders, 10 regime
  rejections), then `scripts/build.py`.
- `verify.sh`: `scripts/verify.py`. It uses an independent reader, a different decode path
  (array byteswap + modular offset, plus struct arithmetic on every 113th row), a full byte
  comparison, statistics recomputed from the stored uint16, and checks of the index, pins,
  plan and manifest totals.

## Caveats

- These are Level-0 DN, not calibrated brightness. Bias, vignetting and stray light are
  included, and so is the onboard ICER3 lossy compression, which shapes the fine-scale
  statistics. That is the native archived product.
- The frames are spread over 2008-2026 at a fixed 4-month sampling. Consecutive frames are
  not a movie sequence.
- Spacecraft roll and the Sun-spacecraft geometry change over the mission (header CROTA,
  DSUN_OBS). Images are kept in their archived orientation, not normalized.
- The `idecomp` Status1 note applies to all 2021+ frames (15 of 45; see above).
- Homogeneity holds by construction (one instrument, mode, onboard program, compression and
  unit). The excluded 2007 and ICER6 frames would be separate regimes.
