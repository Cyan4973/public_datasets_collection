# psp_wispr_inner_l1_binned_dn_i32

Whole Level-1 images from the inner telescope of WISPR, the white-light heliospheric imager
on NASA's Parker Solar Probe. Each sample is one FITS frame: a 960 x 1024 big-endian int32
image, rewritten unchanged as little-endian int32. Each frame is the onboard sum of 5 exposures
with 2x2 pixel binning, losslessly compressed onboard.

- **Source**: NASA GSFC HelioCloud public bucket `gov-nasa-hdrl-data1`, prefix
  `sdac/psp_wispr/fits/L1/YYYYMMDD/` (anonymous HTTPS, not requester-pays).
- **License**: CC0-1.0 under the NASA Science Data license for NASA-led missions
  (<https://science.data.nasa.gov/about/license>). The FITS files carry no restrictive
  notice. Cite Vourlidas et al. 2016 (SSRv 204, 83). Do not attribute outputs to
  NASA, NRL or APL.
- **Scope**: 162 pinned frames, 18 per encounter for PSP encounters 6-14
  (2020-09 to 2022-12). All lie within ±36 h of perihelion, where the spacecraft is at
  0.06-0.12 AU and the scene is brightest. About 640.6 MB to download and about 637 MB of
  primary output.

## Regime (one DN scale)

The header keywords are checked for every frame. The filename's `_NNNN` suffix is an onboard
code (1221 in early 2020, 1211 later), not the detector, so it is not used.

| keyword | value |
|---|---|
| DETECTOR | 1 (inner telescope) |
| NAXIS1 x NAXIS2, BITPIX | 960 x 1024, 32 |
| NBIN1, NBIN2, NBIN | 2, 2, 4 |
| BSCALE, BZERO | 1, 0 |
| NSUMEXP, NSUMBAD | 5, 0 |
| GAINMODE / GAINCMD / OFFSET | LOW / 8 / 2238 |
| COMPRESS | Lossless |
| LEVEL, VERSION | L1, 1 |
| DATAZER | 0 (no zero pixels) |

Encounters 4-5 are left out because they used the HIGH camera gain (GAINCMD 12,
OFFSET 2240), which gives a different DN scale. The same applies to a few HIGH-gain
calibration studies in encounters 12-13. Excluded altogether are WISPR-Outer frames,
full-resolution 1920x2048 frames, V2 reprocessings and lossy onboard compression. Exposure
time (XPOSURE, 16.6-44.8 s summed) varies with the observing study and is recorded per
index row.

## Conversion

The header ends in block 7, so the data starts at byte 20,160. The build reads 983,040
big-endian int32 values, byteswaps them and writes the frame row-major (x fastest). There is
no scaling, masking (DSATVAL and BLANK are header provenance only), cropping or tiling.
Frames that fail the degeneracy checks (dominant value > 0.5%, < 10,000 distinct values, a
constant row or column, a run of 64 or more identical pixels, > 1% saturated pixels) are
dropped and listed in `filtered/<id>/pool_metrics.tsv`.

## Width honesty

Pixel values span about 1,000 to 320,000 DN. The 19-bit saturation value is 524,287. On the
probed frames, 32% of pixels exceed 32,767 and 7-8% exceed 65,535. `verify.sh` prints the
fraction of pixels above 65,535 for each sample and overall, and fails if the overall
fraction is below 2%.

## Files

- `discover.sh`, `scripts/discover.py`: authoring-time S3 listing (with continuation tokens),
  header range reads and selection. They produce `sources.tsv`.
- `download.sh`: fetches the pinned keys and checks each one with `scripts/check_payload.py`:
  size, MD5 equal to the ETag, header regime, pinned header facts, zero padding, and decoded
  min/max equal to DATAMIN/DATAMAX. It records each SHA-256 in `download_plan.tsv`.
- `build.sh`: runs `scripts/selftest.py` (synthetic FITS), then `scripts/build.py`.
- `verify.sh`: runs `scripts/verify.py`, an independent header walker and struct decoder
  that byte-compares every sample and checks the index, the manifest totals and the scope.
