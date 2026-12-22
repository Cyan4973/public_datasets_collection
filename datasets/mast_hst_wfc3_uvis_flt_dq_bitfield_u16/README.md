# HST WFC3/UVIS calwf3 FLT data-quality bitfields (uint16)

The recipe collects 48 whole 4096 x 2051 DQ (data-quality) images of the Hubble Space
Telescope WFC3 UVIS CCDs. They come from 24 full-frame broadband (F606W/F814W) dithered
imaging exposures, two per calendar year from 2009 to 2020, each from a different proposal.
Each exposure gives two samples, one per CCD chip:

- `DQ,1` = FITS EXT 3 = CCDCHIP 2
- `DQ,2` = EXT 6 = CCDCHIP 1

Each sample is the native 16-bit word stored as little-endian uint16.

| | |
|---|---|
| series | `wfc3_uvis_flt_chip_dq_bitfield_u16` (primary, `native_numeric`) |
| samples | 48 = 24 exposures x 2 chips, 16,801,792 bytes each (8,400,896 values) |
| total | 806,486,016 bytes |
| download | 808,599,936 bytes in range GETs; the full 24 FLT files would be ~4.05 GB |
| source | `https://stpubdata.s3.amazonaws.com/hst/public/<ipppss[:4]>/<rootname>/<rootname>_flt.fits?versionId=...` |
| pipeline | calwf3 `3.8.0 (Aug-24-2026)`, OPUS `HSTDP 2026_3`, CRDS `hst_1377.pmap` (all 24 files) |
| license | Public domain / CC0, under the MAST Data Use Policy (see below) |

## What the values are

This is the archived calwf3 DQ product: a per-pixel bitfield. It is not an image intensity,
and its magnitude has no meaning. It is the same kind of material as the accepted
`ps1_gpc1_ipp_warp_mask_bitfield_u16` (PS1 IPP warp masks, u16) and
`mast_jwst_nircam_sw_rate_dq_flag_word_u32` (JWST DQ words, u32). The UVIS flag bits come
from WFC3 Data Handbook table 2.7:

| value | meaning |
|---|---|
| 1 | Reed-Solomon decoding error |
| 2 | data replaced by fill value |
| 4 | bad detector pixel |
| 8 | unused |
| 16 | stable hot pixel |
| 32 | unstable pixel (only after 2012-11-08; earlier both kinds are 16) |
| 64 | obsolete warm pixel |
| 128 | bad pixel in bias |
| 256 | full-well saturation |
| 512 | bad or uncertain flat value |
| 1024 | charge trap / sink pixel |
| 2048 | A-to-D saturation |
| 4096 | cosmic ray detected by AstroDrizzle |
| 8192 | cosmic ray detected by calwf3 CR-SPLIT/RPT-OBS combination |
| 16384 | ghost/crosstalk (not used) |

Bit 15 is never set, so the signed FITS `BITPIX = 16` words are 0..32767. Without
`BZERO`, they equal the uint16 output bit for bit. The recipe asserts this.

The content of a sample has three parts:

- **Static detector flags:** bad pixels, bad columns, hot and unstable pixels, charge traps,
  and flat flags. They come from the reference files of the exposure date. Their density
  grows with detector ageing: the discovery-stripe zero fraction falls from about 98.4%
  in 2009 to about 93.7% in 2020.
- **Field-dependent saturation:** bits 256 and 2048.
- **Per-exposure cosmic-ray flags:** bit 4096.

**CR-flag state (homogeneity).** Every selected exposure is the first `EXP-DTH` member of a
dither association with `CRCORR=OMIT`. The pipeline AstroDrizzle step therefore wrote
cosmic-ray flags (bit 4096) back into its FLT DQ, and calwf3 `wf3rej` never ran, so bit 8192
never appears. Download, build and verify enforce this: every chip must contain bit 4096
and no bit 8192. CR-SPLIT/RPT-OBS associations and singletons (no CR flags) are excluded,
so the two states are never mixed.

**Fill.** Zero, meaning no flag, is the native good-pixel word. It covers 93.6-98.5% of the
pixels in the discovery stripes. On the full built frames it covers 92.85-98.35% (median
95.55%), with 23-56 distinct words per chip. The Strict v2 fill warning (one value >= 80%)
fires, as expected. The bytes are very compressible, which is what a real DQ plane looks
like.

Realized full-frame statistics (from `samples.jsonl`, build of 2026-12-22):

| Year | Chips | Zero fraction (min-max) | Distinct words (min-max) |
|---|---|---|---|
| 2009 | 4 | 98.20-98.35% | 25-34 |
| 2010 | 4 | 97.34-97.72% | 25-27 |
| 2011 | 4 | 97.27-97.45% | 23-31 |
| 2012 | 4 | 97.39-97.56% | 24-27 |
| 2013 | 4 | 95.39-96.52% | 34-56 |
| 2014 | 4 | 95.60-96.29% | 40-52 |
| 2015 | 4 | 94.83-95.43% | 40-50 |
| 2016 | 4 | 93.70-95.14% | 35-47 |
| 2017 | 4 | 94.70-95.84% | 32-42 |
| 2018 | 4 | 94.59-94.90% | 36-44 |
| 2019 | 4 | 93.13-94.02% | 37-48 |
| 2020 | 4 | 92.85-93.65% | 34-43 |

**Breadth check.** `tools/autocollect/zlsim.py gate` (Strict v2) gives verdict STRONG with
no redundant series and no sibling clones. The nearest family is
`ps1_gpc1_ipp_warp_mask_bitfield_u16` at feature distance 0.99 (clone threshold 0.15), with
bits-per-frame difference 0.58 and best ratio 79.5 versus 44.6 here. The only flag is the
expected fill warning.

## Selection (deterministic)

`discover.sh` documents the selection and writes `sources.tsv`. It makes metadata probes
only: headers, 512 KiB DQ stripes and tiny asn tables. The steps are:

1. Query MAST `Mast.Caom.Filtered` for HST, WFC3/UVIS, filters F606W/F814W, PUBLIC
   science rows. The query returns 33,292 rows. Keep the association rows
   (`i?????##0`) with `t_exptime >= 340` s, grouped by the calendar year of `t_min`.
2. For each year from 2009 to 2020, walk that year's associations in
   `sha256("hst-wfc3-uvis-flt-dq:" + obs_id)` order, skipping proposals already used.
   - Read the asn table and take its first present `EXP-DTH` member.
   - Range-read the member's `_flt.fits` headers through the pinned S3 `versionId`.
   - Check the header regime: `INSTRUME=WFC3`, `DETECTOR=UVIS`, `SUBARRAY=F`,
     `OBSTYPE=IMAGING`, `EXPFLAG=NORMAL`, `ASN_MTYP=EXP-DTH`, `CRCORR=OMIT`, filter,
     full-frame aperture, `EXPTIME` from 340 to 720 s, and `CAL_VER` pin.
   - Walk the HDU chain and check the DQ stripes.
   - Keep the first two accepted exposures of the year.
3. Pin for each file: the URL with versionId, the ETag, the object size, `CAL_VER`,
   `CRDS_CTX`, `BPIXTAB`, all byte offsets, and one SHA-256 over all header bytes.

The discovery log (`discover_log.tsv`) lists 183 associations probed for 2009-2020 and
24 accepted.

**Why 2009-2020, not through 2025.** On 2026-12-22, every probed FLT from 2021-2025 on the
bucket was still `CAL_VER 3.7.3 (Jan-07-2026)`, apparently because MAST's 3.8.0
reprocessing had not reached those years yet. A few 2019-2020 files were also still 3.7.3.
The recipe keeps one calwf3 version, so those years are left out rather than mixing two
pipeline versions. Once the bucket is fully reprocessed, a later revision could extend
the scope by re-running `discover.sh` with `YEARS` widened.

## Scripts

- `download.sh` runs the selftest, then fetches the policy page as best-effort rights
  evidence.
  - Per file, it fetches six ranges: primary+SCI,1 header, ERR,1 header, DQ,1
    header+data, SCI,2 header, ERR,2 header, and DQ,2 header+data. DQ ranges come in
    4 MiB sub-ranges, which makes them resumable.
  - Every reply must be `206` with the exact `Content-Range`, the pinned ETag and the
    pinned `x-amz-version-id`. `--max-filesize` blocks any whole-file fallback.
  - Each file then gets the full semantic check (`scripts/check_payload.py file`). The
    two DQ data-unit SHA-256s go to `download_plan.tsv`. Since the first download run
    (2026-12-22) they are also frozen in the `dq1_sha256`/`dq2_sha256` columns of
    `sources.tsv`, so a later re-download must reproduce the same DQ bytes.
- `build.sh` re-runs the selftest and the full check, then requires the DQ SHA-256s to
  match `download_plan.tsv`, and the frozen `dq*_sha256` pins in `sources.tsv` when they
  are present. It writes `<rootname>_ccdchip<N>.u16` and `samples.jsonl`. Each index row
  carries the standard fields plus chip, extension, year, proposal, filter, `EXPTIME`,
  `CAL_VER`, zero count and fraction, distinct count, per-bit counts, top codes and
  SHA-256s.
- `verify.sh` (`scripts/verify.py`) does not import the helper module. It re-walks the
  pieces with its own card reader and re-decodes the DQ through `array('h')` byteswap.
  - It byte-compares every sample and recomputes the statistics.
  - It enforces the content rules: no negative word, non-constant, at least 6 distinct
    words, bit 4096 present, bit 8192 absent, no duplicates.
  - It checks scope (2 per year from 2009 to 2020, 24 distinct proposals, one `CAL_VER`)
    and the manifest totals.

Pure standard-library Python; network I/O is curl only.

## Rights

MAST Data Use Policy (<https://archive.stsci.edu/publishing/data-use>, fetched
2026-12-22): "Most data hosted at MAST are in the public domain. Per NASA policy, they are
licensed under CC0 and therefore do not have restrictions on use." The exceptions are
exclusive-access data, community HLSPs (CC BY 4.0), and DSS/GSC. None applies here: the
CAOM rows are `dataRights=PUBLIC`, the objects come from the anonymous `hst/public/`
prefix, and these are mission pipeline products. Please acknowledge HST/WFC3, MAST and
STScI.

## Caveats

- **Version drift.** MAST reprocesses FLTs. The pinned S3 object versions stay
  addressable until MAST deletes them. If one disappears, or any pin mismatches,
  `download.sh` fails, and `discover.sh` must be re-run. A new calwf3 version is never
  accepted silently.
- **Bit 32.** The unstable-pixel flag (32) exists only after 2012-11-08. This is a
  documented change of the static flag vocabulary within one DQ definition, not a
  different material.
- **Post-flash.** 4 of the 24 exposures use a small post-flash (`FLASHLVL` 4-10 e-). It
  does not change the DQ semantics.
- **Discovery figures.** The 93.6-98.5% and 98.4%-to-93.7% zero fractions come from the
  64-row discovery stripes. The table above gives the full-frame values.
