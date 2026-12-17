# SDO/HMI vector magnetogram radial field Br int32 development

## Outcome

Accepted `nasa_heliocloud_sdo_hmi_vector_br_i32`. It holds whole full-disk SDO/HMI radial magnetic field (Br) images from the disambiguated `hmi.B_720s` vector inversion, as re-gridded by NASA HelioCloud. They are emitted as the archive's native int32 codes (0.01 G per code).

This family differs from the accepted `nasa_heliocloud_sdo_hmi_dopplergram_i16`. That recipe uses the same bucket and geometry, but a different product sub-prefix (`V/` instead of `B/`), a different observable (line-of-sight velocity) and a different width. It also differs from `jsoc_hmi_sharp_patch_masks_u8`, which holds categorical confidence codes. No full-disk magnetogram family exists locally or downstream at any width. The novelty kind is `new_quantity`.

## Source and rights

- Source: the anonymous NASA GSFC HelioCloud bucket `gov-nasa-hdrl-data1`, objects `sdac/sdo/hmi/<YYYYMMDD>/B/sdo_hmi_h2_<date>T<HHMMSS>_Br_v1.fits`.
- Pinned objects: 13, totalling 289,768,320 bytes. Each is pinned by S3 Size, by ETag (11 plain MD5s and two 8 MiB multipart `-3` ETags, all recomputed), by the FITS DATASUM and by 13 header facts. Its SHA-256 is recorded at download.
- Provenance: `DRMS_ID = 'hmi.Bptr_720s_hc:<recnum>:Br'`, `ORIGIN = 'SDO/JSOC-SDP'`, `SOURCE = 'hmi.B_720s[...]'`.
- License: CC0-1.0. Every header carries `LICENSE = 'LICENSE ' / CC0 1.0`. The JSOC CC0 Notice waives all copyright and related rights for the JSOC data series `sdo.X`, `hmi.X` and `aia.X`; attribution is requested but not required. The NASA SDO data rules page adds that SDO images and movies "are not copyrighted unless explicitly noted". The evidence pages were fetched at download: JSOC sha256 7784…c5c4, SDO rules sha256 2ef9…ae4.

## Shape and conversion

Each natural record is one 12-minute T_REC slot: one 4096 x 4096 frame at 0.5 arcsec/pixel, centred at CRPIX 2048.5 with solar north up.

The selection rule takes the first QUALITY-0 Br key of the day, in key order, on each 1 January from 2011 to 2023:
- 00:00 TAI on 11 dates;
- 2013-01-01 at 01:12, because its 00:00 to 01:00 slots carry QUALITY 0x400;
- 2017-01-01 at 00:12, because its 00:00 slot carries QUALITY 0x10000.

The FITS files are tile-compressed BINTABLEs: RICE_1, ZBITPIX 32, one 4096-pixel row per tile, BLOCKSIZE 32, BYTEPIX 4. A pure-stdlib 32-bit Rice decoder equivalent to CFITSIO decodes each tile. The codes are written little-endian in FITS row order, with BSCALE 0.01 not applied and BLANK -2147483648 kept for off-disk pixels.

Bp, Bt and the `*_err` uncertainty files are never fetched. The headers have no DATAVALS or MISSVALS keywords, so the blank policy is checked geometrically:
- the valid area must be 0.97 to 1.002 x pi (RSUN_OBS/0.5)^2;
- no valid pixel may lie beyond RSUN + 2 px;
- at most 2% blanks inside RSUN − 4 px.

## Accepted output

- Primary samples: 13 (6 HMI_SIDE1 frames for 2011-2016, 7 HMI_COMBINED frames for 2017-2023)
- Primary values: 218,103,808 (16,777,216 per sample)
- Primary bytes: 872,415,232
- Blank (INT_MIN) share: 28.79%. Valid area is 0.998 x the nominal disk in every frame, with 0 blanks inside RSUN − 4 px.
- Valid code range: -305,386 to +270,371. Max |code| is 305,386 (19 bits).
- Valid codes outside int16: 0.4955% overall. Per frame this runs from 0.087% (2020) to 1.134% (2023). The 2018-2020 frames have no codes outside int18.
- Distinct valid codes per frame: 67,142 to 144,333
- Strict v2: STRONG. The nearest family is `local:comet_licsar_s1_unwrapped_phase_f32` (fdist 0.7877, d_bf 0.007, c_top3 0.1855), with best_bf 2.39 (top operation `zl.delta_int`) and gap_pct -3.93. No redundant series, sibling clones, fill warnings or interleave warnings were reported.

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`: re-run by the judge, exit 0. The independent byte-wise Rice decoder in `verify.py`, which does not import the build module, matched every row of all 13 samples. The index statistics, manifest totals, uniqueness and the scope of one frame per year from 2011 to 2023 were all re-checked.
- `build.sh` reads only local files. `selftest.py`, a port of CFITSIO fits_rcomp covering fs -1 to 25 and wraparound, passed in the build log. No credentials or network calls appear in the build or verify path.
- Bytes, inspected with stdlib `array` on all 13 samples:
  - Codes are signed and zero-centred.
  - The median |code| rises from about 500 at disk centre to about 7,000 near the limb, the expected HMI vector-Br noise profile.
  - Adjacent-pixel differences are about half those of random pairs, equally in x and y, so this is a coherent 2-D image.
  - Decoded min/max equal round(100 x DATAMIN/DATAMAX) exactly.
  - Blanks are only row-end runs, with no blanks inside the disk.
- Width: the top byte is sign extension, but int32 is the archive's ZBITPIX and 0.50% of codes need 17-19 bits. int32 is therefore the minimal lossless width; nothing was widened.
- Rights: the judge read the JSOC CC0 page, the SDO rules page and a FITS header (LICENSE CC0 1.0, DRMS_ID hmi.Bptr_720s_hc).
- Novelty: `novelty.py --url` matches only the Dopplergram recipe, which uses a different product and file. `--type/--instrument/--archive` returned 0 matches each. The vocabulary and the downstream corpus have no magnetogram family.
- Volume: 13 whole frames. The 1 GB cap and the ban on cropping set the count: a 14th frame would be 939.5 MB, and 872 MB is already well above the ~100 MB downstream sub-sample.
- Tooling note (not a recipe defect): `tools/autocollect/novelty.py --url` currently crashes with `ValueError: Invalid IPv6 URL` on a malformed URL in some other recipe. The judge ran it through a wrapper in /tmp that catches this error.
