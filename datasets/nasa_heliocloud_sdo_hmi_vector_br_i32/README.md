# SDO/HMI full-disk vector magnetograms, radial field Br, native int32 codes (NASA HelioCloud)

This recipe collects 13 whole 4096 x 4096 images of the radial component Br of
the photospheric magnetic field. They come from the Helioseismic and Magnetic
Imager (HMI) on NASA's Solar Dynamics Observatory. The product is the
disambiguated vector-field series `hmi.B_720s`, re-gridded to 0.5 arcsec/pixel
by NASA HelioCloud. There is one QUALITY-0 frame per 1 January from 2011 to
2023. Each frame is emitted as the stored int32 codes (0.01 G per code),
decoded losslessly from RICE_1 tile-compressed FITS.

- Source: anonymous NASA GSFC HelioCloud bucket `gov-nasa-hdrl-data1`, prefix
  `sdac/sdo/hmi/<YYYYMMDD>/B/`, files `sdo_hmi_h2_<date>T<HHMMSS>_Br_v1.fits`.
- License: **CC0-1.0**. Every file's header carries the card
  `LICENSE = 'LICENSE ' / CC0 1.0` and `SOURCE = 'hmi.B_720s[...]'`. The JSOC
  CC0 notice (<http://jsoc.stanford.edu/JSOC_Data_Policy.html>) waives all
  copyright and related rights for the JSOC data series `sdo.X`, `hmi.X` and
  `aia.X`. The NASA SDO rules page adds that SDO data are "not copyrighted
  unless explicitly noted". Attribution is requested, not required: "Courtesy
  of NASA/SDO and the AIA, EVE, and HMI science teams." The accepted recipe
  `nasa_heliocloud_sdo_hmi_dopplergram_i16` uses the same bucket under the same
  notice.
- Output: 13 samples x 16,777,216 int32 = 872,415,232 bytes, from 289,768,320
  downloaded bytes. **The 1 GB primary cap sets the frame count**: a 14th frame
  (for example 2010-07-01) would bring the output to 939.5 MB.

## Files

| file | role |
| --- | --- |
| `sources.tsv` | the 13 pinned frames: key, size, S3 ETag, Last-Modified, selection rule, and 13 header facts (FILENAME, T_REC, T_OBS, INSTRUME, QUALITY, QUAL_ME, RSUN_OBS, INVNPRCS, DATAMEDN, DATAMIN, DATAMAX, DATASUM, CHECKSUM) |
| `discover.sh`, `scripts/discover.py` | authoring only: resolves `sources.tsv` with ListObjectsV2 and 20,160-byte header range reads |
| `download.sh` | fetches the 13 files (resumable `curl -C -`, stall-based limits) plus best-effort rights/provenance pages; validates each file with `scripts/check_payload.py` and writes `download_plan.tsv` with SHA-256s |
| `build.sh` | runs `scripts/selftest.py`, then `scripts/build.py` |
| `verify.sh` | runs `scripts/verify.py`, which is independent and does not import `hmi_fits.py` |
| `scripts/hmi_fits.py` | FITS header walker, header regime, DATASUM, S3 ETag, bit-string 32-bit Rice decoder |

## Selection rule

The target dates are 1 January of each year from 2011 to 2023: 13 dates over
13 calendar years. They cover the rise, maximum and decline of solar cycle 24
and the rise of cycle 25. All frames are near perihelion: RSUN_OBS is
975.9-976.1 arcsec, so the disk radius is about 1952 px.

For each date, the rule lists the day's `B/` prefix and keeps only the `_Br_`
keys. Bp, Bt and the `*_err` files are dropped. The remaining keys are sorted,
which puts them in T_REC order. The rule then takes the first key whose header
passes the regime with `QUALITY == 0`:

- 00:00:00 TAI on 11 dates;
- 01:12:00 on 2013-01-01, because all six slots from 00:00 to 01:00 carry
  QUALITY 0x400;
- 00:12:00 on 2017-01-01, a leap-second day whose 00:00 slot carries QUALITY
  0x10000.

The header regime is enforced at download, build and verify:

- an empty primary HDU, then a BINTABLE with `ZIMAGE`, `ZBITPIX 32`,
  `ZCMPTYPE RICE_1`, `ZTILE 4096 x 1`, `BLOCKSIZE 32`, `BYTEPIX 4`, and no
  ZSCALE, ZZERO, ZBLANK or ZQUANTIZ;
- `CONTENT 'HMI vector component Br'`, `BUNIT Mx/cm^2`, `BSCALE 0.01`,
  `BZERO 0`, `BLANK -2147483648`, `SOURCE hmi.B_720s[...]`;
- `CDELT 0.5`, `CRPIX 2048.5`, `CROTA2 0`, `CADENCE 720`, and a LICENSE card
  whose comment contains `CC0`.

## Conversion

1. Walk the headers. The BINTABLE data starts at byte 17,280.
2. Read the 4096 big-endian `1PB` descriptors (length, heap offset).
3. Rice-decode each 4096-pixel row tile, following CFITSIO `fits_rdecomp`, the
   4-byte variant. A tile starts with a 4-byte big-endian seed. Each 32-pixel
   block has a 5-bit code. fs = -1 repeats the previous pixel. fs = 25 stores
   verbatim 32-bit zigzag differences. Otherwise the differences are coded as
   unary plus fs bits. Differences accumulate modulo 2^32.
4. Write the codes little-endian, row-major in FITS order: x fastest, the first
   row is the southern edge of the image, solar north is up.

The codes are not scaled: Br [G] = 0.01 x code. Nothing is cropped, tiled,
widened or narrowed. Decoding streams one row tile at a time, so memory stays
bounded by the compressed file plus one row and a value histogram. The pure
Python decoder takes about 10 s per frame.

## Missing values: the off-disk mask

`BLANK -2147483648` (INT_MIN) is the archive's native marker for pixels
without an inversion result, which is the area outside the photosphere. That
is about 28.7% of each frame. The blanks are kept as stored. They form one
run at each end of every disk row, plus fully blank rows above and below the
disk.

The HelioCloud Br headers have **no** `DATAVALS`, `MISSVALS` or `TOTVALS`
keywords. The count-equality check used by the Dopplergram recipe is
therefore not available, so the policy is checked geometrically:

- `build.py` and `verify.py` require the valid count to be
  0.97..1.002 x pi (RSUN_OBS/0.5)^2.
- `verify.py` requires every non-blank pixel to lie within `RSUN_OBS/0.5 + 2`
  px of the centre, and at most 2% blanks inside `RSUN - 4` px.

On the authoring probe (a 3 MB range read of 2015-01-01 covering the southern
828 rows), the valid span of each disk row ends about 1.4 px inside the
nominal limb. No valid pixel lay outside the disk.

## Header statistics as consistency checks

DATAMIN, DATAMAX and DATAMEDN come from the HelioCloud DRMS series
(`hmi.Bptr_720s_hc`) and were computed before quantization. The checks are
therefore inequalities and tolerances:

- the decoded min/max x 0.01 must cover DATAMIN/DATAMAX within one code;
- the median of valid codes x 0.01 must be within 5 G of DATAMEDN.

This mirrors the V recipe, where the decoded extremes matched the header to
within 0.1 m/s. At build (2026-12-16) all 13 frames passed both checks with
the tolerances unchanged. No loosening was needed.

## Width usage (honesty note)

int32 is the native storage of this product, not a widening. However, the
32-bit range is used only partly:

- Quiet-Sun inversion noise is of order 100 G, about ±10,000 codes, which fits
  in about 16 bits.
- Header extremes of 1,270-3,050 G (codes of about ±127,000-305,000, 18-19
  bits) occur only in sunspots and plage.
- In the authoring probe region (quiet southern limb of 2015-01-01), only
  0.3% of the valid codes fell outside the int16 range; the max |code| there
  was 114,743.
- The top byte is otherwise sign extension, plus the 0x80000000 blank runs.

`build.py` records, for every frame, the count of valid codes outside int16
and outside int18 and the max |code| (`frame_stats.tsv` and the index), so the
real usage is measured, not asserted.

Realized at build (2026-12-16), over the valid (non-BLANK) codes:

| date | min code | max code | outside int16 | outside int18 | distinct codes |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2011-01-01 | -255,802 | 216,775 | 0.339% | 0.0116% | 94,559 |
| 2012-01-01 | -246,533 | 270,371 | 0.893% | 0.0321% | 129,937 |
| 2013-01-01 | -296,290 | 223,912 | 0.575% | 0.0210% | 112,660 |
| 2014-01-01 | -228,431 | 267,843 | 0.825% | 0.0296% | 127,914 |
| 2015-01-01 | -271,669 | 259,764 | 0.862% | 0.0450% | 131,018 |
| 2016-01-01 | -305,386 | 267,968 | 0.595% | 0.0064% | 112,070 |
| 2017-01-01 | -155,790 | 152,083 | 0.211% | 0.0005% | 81,591 |
| 2018-01-01 | -144,014 | 127,269 | 0.104% | 0 | 69,824 |
| 2019-01-01 | -132,805 | 134,908 | 0.090% | 0 | 67,808 |
| 2020-01-01 | -137,397 | 116,476 | 0.087% | 0 | 67,142 |
| 2021-01-01 | -283,406 | 184,583 | 0.300% | 0.0069% | 90,518 |
| 2022-01-01 | -252,519 | 249,443 | 0.427% | 0.0154% | 101,879 |
| 2023-01-01 | -286,290 | 268,810 | 1.134% | 0.0566% | 144,333 |

Overall, 0.50% of the valid codes fall outside int16, and the max |code| is
305,386 (19 bits). Usage follows the solar cycle. It is high over
2012-2016 (cycle 24 maximum) and in 2023 (the largest share, 1.13%). At the
2018-2020 minimum, no code needs more than 18 bits.
The blank share is 28.79%. Every frame's valid area is 0.998 x the nominal
disk area, with zero blanks inside RSUN - 4 px.

## Integrity

- **Download.** Each file must match the pinned size and S3 ETag. The ETag is
  recomputed: a plain MD5, or the MD5 of 8 MiB part MD5s for the two `-3`
  objects. The part size was confirmed with `HEAD ?partNumber=1`. The FITS
  `DATASUM` must also match. Each file's SHA-256 goes into
  `download_plan.tsv` and into the index (`source_sha256`).
- **Decoders.** `selftest.py` encodes synthetic rows with a port of CFITSIO
  `fits_rcomp` for int32. The rows cover BLANK runs (fs = -1), every fs from 0
  to 24, fs = 25 verbatim 32-bit differences (the path taken at every
  limb crossing, where INT_MIN meets disk values), and INT_MIN <-> INT_MAX
  wraparound. Both decoders must reproduce the rows exactly and must reject
  truncated and over-long tiles. A synthetic 4096 x 4096 FITS must decode
  identically through both frame paths. Broken headers, checksums and
  LICENSE cards must be rejected.
- **Real data.** The two decoders agree on all 828 rows of the real
  range-read probe. A synthetic full-disk frame passes both `build.process`
  and `verify.check_one` end to end.

## Homogeneity and caveats

- **One regime.** There is one product and one component (Br), one unit and
  code lattice (0.01 G), one geometry (4096 x 4096 at 0.5 arcsec, centred,
  north up), and one slot rule. Frame-to-frame differences are physical:
  solar activity (cycle 24 maximum in 2014, minimum in 2019-2020), B0/P angle
  and disk radius.
- **Excluded siblings.** Bp and Bt are the symmetric horizontal siblings of Br
  and are excluded. The `*_err` files are uncertainties, a different quantity.
- **Camera mode.** HMI used the side camera alone until 2016-04-13
  (`HMI_SIDE1`, 2011-2016, 6 frames) and both cameras afterwards
  (`HMI_COMBINED`, 2017-2023, 7 frames). The observable and code scale are the
  same, but the noise level differs slightly.
- **Re-gridding.** These are NASA's re-gridded HelioCloud files (a level-2
  inversion product, resampled), not the JSOC originals. This is the archived
  numeric product as published.
- **Nearest families.**
  - `nasa_heliocloud_sdo_hmi_dopplergram_i16`: same bucket and geometry, but a
    different observable (velocity), a 16-bit width and a different value
    distribution.
  - `jsoc_hmi_sharp_patch_masks_u8`: confidence masks.
  - `nasa_sdo_aia_synoptic_i32`: positive EUV intensities.
  - The rejected `jsoc_hmi_synoptic_mr_carrington_f32`: smooth float
    Carrington maps.

  The byte-level breadth gate (Strict v2) is the real novelty test here.
