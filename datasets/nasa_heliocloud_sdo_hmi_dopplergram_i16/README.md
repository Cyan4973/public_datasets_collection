# SDO/HMI full-disk line-of-sight Dopplergrams, native int16 codes (NASA HelioCloud)

This recipe collects 25 whole 4096 x 4096 Dopplergrams of the solar photosphere
from the Helioseismic and Magnetic Imager (HMI) on NASA's Solar Dynamics
Observatory. The product is `hmi.V_720s`, re-gridded to 0.5 arcsec/pixel by NASA
HelioCloud. There is one frame per 1 January and 1 July from 2010-07-01 to
2022-07-01. Each frame is emitted as the stored int16 codes (0.5 m/s per code),
decoded losslessly from RICE_1 tile-compressed FITS.

- Source: anonymous NASA GSFC HelioCloud bucket `gov-nasa-hdrl-data1`, prefix
  `sdac/sdo/hmi/<YYYYMMDD>/V/` (SDAC holdings, 2010-04-30 .. 2023-05-31).
- License: **CC0-1.0**. Every file's header carries `LICENSE = 'CC0-1.0'` and
  points to <http://jsoc.stanford.edu/JSOC_Data_Policy.html>. That page is the
  JSOC CC0 notice, which waives all copyright and related rights for the JSOC
  data series `sdo.X`, `hmi.X` and `aia.X` (the header `SOURCE` is
  `hmi.V_720s[...]`). The NASA SDO rules page
  (<https://sdo.gsfc.nasa.gov/data/rules.php>) adds that SDO data are "not
  copyrighted unless explicitly noted". Attribution is requested, not required:
  "Courtesy of NASA/SDO and the AIA, EVE, and HMI science teams."
- Output: 25 samples x 16,777,216 int16 = 838,860,800 bytes from 399,934,080
  downloaded bytes.

## Files

| file | role |
| --- | --- |
| `sources.tsv` | the 25 pinned frames: key, size, S3 ETag, Last-Modified, selection rule, and 14 header facts (T_REC, T_OBS, INSTRUME, QUALITY, DATAVALS, MISSVALS, TOTVALS, RSUN_OBS, OBS_VR, DATAMEDN, DATAMIN, DATAMAX, DATASUM, CHECKSUM) |
| `discover.sh`, `scripts/discover.py` | authoring only: resolves `sources.tsv` with ListObjectsV2 and 14,400-byte header range reads |
| `download.sh` | fetches the 25 files (resumable `curl -C -`, stall-based limits) plus best-effort rights/provenance pages; validates each file with `scripts/check_payload.py` and writes `download_plan.tsv` with SHA-256s |
| `build.sh` | runs `scripts/selftest.py`, then `scripts/build.py` |
| `verify.sh` | runs `scripts/verify.py` (independent: does not import `hmi_fits.py`) |
| `scripts/hmi_fits.py` | FITS header walker, header regime, DATASUM, S3 ETag, bit-string Rice decoder |

## Selection rule

Target dates are 2010-07-01, then 1 January and 1 July of each year 2011..2022:
25 dates over 13 calendar years. They cover the rise, maximum and decline of
solar cycle 24 and the start of cycle 25, and the yearly swing of the Sun-SDO
distance (disk radius 944-976 arcsec).

For each date, the V keys of the day are taken in listing order, which is
T_REC order because the key embeds `THHMMSS`. The rule keeps the first key
whose header passes the regime with `QUALITY == 0`. That is the 00:00:00 TAI
slot on 23 dates. On 2012-07-01 (QUALITY 0x400) and 2017-01-01 (QUALITY
0x10000), the 00:12:00 slot is used instead. Both are leap-second days.

Header regime (enforced at download, build and verify):

- an empty primary HDU, then a BINTABLE with `ZIMAGE`, `ZBITPIX 16`,
  `ZCMPTYPE RICE_1`, `ZTILE 4096 x 1`, `BLOCKSIZE 32`, `BYTEPIX 2`
- `CONTENT 'DOPPLERGRAM'`, `BUNIT m/s`, `BSCALE 0.5`, `BZERO 0`, `BLANK -32768`
- `PROC_LEV level_2HC`, `CDELT 0.5`, `CRPIX 2048.5`, `CROTA2 0`, `CADENCE 720`,
  `LICENSE CC0-1.0`

Only the V product is fetched. M, Ic, Ic_noLimbDark and B are different
quantities and are never mixed in.

## Conversion

1. Walk the headers. The BINTABLE data starts at byte 14,400.
2. Read the 4096 big-endian `1PB` descriptors (length, heap offset).
3. Rice-decode each 4096-pixel row tile, following CFITSIO `fits_rdecomp_short`.
4. Write the codes little-endian, row-major in FITS order: x fastest, the first
   row is the southern edge of the image, solar north is up and solar west is
   to the right.

The codes are not scaled: velocity = 0.5 m/s x code. Nothing is cropped,
tiled or widened.

## Missing values: the off-disk mask

`BLANK -32768` is the archive's native marker for pixels without data. In these
frames it is the area outside the photosphere: 28.8-33.4% of each frame (31.2%
overall). The share follows the yearly change of disk size, since the image
grid is fixed at 0.5 arcsec. The blanks are kept as stored because they belong
to the natural record. They form one contiguous run at each end of every disk
row, plus fully blank rows above and below the disk. Replacing them, or
cropping the disk, would invent a representation the archive does not have.

The policy is checked exactly:

- The non-blank count must equal header `DATAVALS`. It did on the authoring
  probe (11,227,531 for 2013-06-01).
- `MISSVALS` must equal `TOTVALS - DATAVALS`. `MISSVALS` counts the missing
  pixels of the original level-1.5 footprint, so it is **not** the blank count
  of the re-gridded frame. On the probe, `MISSVALS` = 432,451 while the frame
  has 5,549,685 blanks.
- verify.py requires every non-blank pixel to lie within `RSUN_OBS/0.5 + 2` px
  of the centre, and at most 2% blanks inside `RSUN - 4` px. The probe frame has
  0 such inner blanks.

So the fill is exactly the off-disk mask, not a data gap.

## Header statistics as consistency checks

`DATAMIN`, `DATAMAX` and `DATAMEDN` describe pixels within 99% of the solar
radius and were computed before quantization. The checks are therefore
inequalities and tolerances, not equalities:

- decoded min/max x 0.5 must cover DATAMIN/DATAMAX within 0.25 m/s;
- the median of all valid codes x 0.5 must be within 25 m/s of DATAMEDN.

On the probe, the median of valid codes is 2248.5 m/s against DATAMEDN
2248.41, and the extremes are -1064.5 / 5586.5 m/s against DATAMIN/DATAMAX
-1064.4 / 5586.5 (as recorded in the scout card).

`DATAMIN2`, `DATAMAX2` and `DATAMED2` (about ±9.5 km/s) and the `[Gauss]` unit
comments come from the pre-HelioCloud series. They do not describe the stored
frame and are not used.

## Integrity

- **Download.** Each file must match the pinned size and the S3 ETag. The ETag
  is recomputed: a plain MD5 for the 2014+ objects re-uploaded on 2025-11-12,
  and the MD5 of 8 MiB part MD5s for the 2010-2013 `-2` objects (checked on the
  probe file). The FITS `DATASUM` must also match. The file's own SHA-256 goes
  into `download_plan.tsv` and into the index (`source_sha256`).
- **Decoders.** `selftest.py` encodes synthetic rows with a port of CFITSIO
  `fits_rcomp_short`: fs = -1 runs, every fs 0..13, fs = 14 verbatim
  differences and int16 wraparound. Both decoders must reproduce them exactly
  and must reject truncated and over-long tiles. A synthetic 4096 x 4096 FITS
  must decode identically through both frame paths, and broken headers or
  checksums must be rejected.
- **Real frame.** On the real 2013-06-01 frame, the bit-string decoder and the
  byte-wise decoder agree on all 16,777,216 pixels, and the DATASUM matches.
  Each decoder takes about 4-5 s per frame.

## Homogeneity and caveats

- **One regime.** There is one product, one unit and one code lattice (0.5 m/s),
  one geometry (4096 x 4096 at 0.5 arcsec, centred, north up) and one UT slot
  rule. Frame-to-frame differences are physical: SDO radial velocity (disk
  median 1.83-2.52 km/s, following OBS_VR), disk radius, B0/P geometry and
  solar activity.
- **Camera mode.** HMI used the side camera alone until 2016-04-13
  (`HMI_SIDE1`, 12 frames) and both cameras afterwards (`HMI_COMBINED`, 13
  frames). The observable and the code scale are the same, but the noise level
  differs slightly.
- **Re-gridding.** These are NASA's re-gridded HelioCloud files, not the JSOC
  originals. The bicubic resampling from 0.504 to 0.5 arcsec can leave a weak
  "waffle" texture, according to the HelioCloud description. This is the
  archived numeric product as published.
- **Spacecraft velocity.** The HelioCloud description PDF says the V series has
  the spacecraft velocity removed. The stored frames do not support that: their
  disk median tracks `OBS_VR`. The README describes the data as observed.
- **Compressibility.** The disk interior is noise-like at the pixel scale.
  zlib -6 reaches 0.60 on the probe frame and xz reaches 0.37 on its first
  quarter, the blank runs included. Per-row structure comes from the rotation
  gradient and the blank runs. The byte-level breadth gate (zlsim) is the real
  test of novelty here.
