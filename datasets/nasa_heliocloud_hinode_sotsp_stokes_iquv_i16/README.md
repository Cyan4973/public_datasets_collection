# Hinode SOT/SP level-1 Stokes I/Q/U/V slit spectra (int16)

This recipe collects 1,496 whole slit exposures from the Spectro-Polarimeter (SP)
of the Solar Optical Telescope on Hinode. The files are the HAO CSAC level-1
`SP3D*.fits` products, served by the anonymous NASA GSFC HelioCloud bucket
(`gov-nasa-hdrl-data1`, `sdac/hinode/sot/level1hao/`). Each file is one slit
position of a raster map and becomes one sample: an int16 cube
`[4 Stokes I,Q,U,V][384 slit pixels][112 wavelengths]`.

- **Material**: full-Stokes spectra of the photospheric Fe I 630.15/630.25 nm
  line pair along the slit.
  - **I** (plane 0) is a positive intensity. Middle-file ranges run from about
    1,700 to 20,000 counts; the two absorption lines dip to about 40% of the
    continuum.
  - **Q, U, V** (planes 1-3) are signed polarization signals centred on 0. They
    reach a few thousand counts in magnetic regions: Zeeman signatures of the
    vector magnetic field.

  Values are HAO SP_PREP calibrated counts: dark-subtracted, flat-fielded and
  polarization-calibrated.
- **Regime**: one observing mode and one onboard processing setting. Every file
  is checked:
  - **Fast map**: `SPNINT 2`, `EXPTIME 1.6` s, `SCN_SUM 2` / `SCN_STEP 1`
    (0.297 arcsec steps), `CAMSSUM 2` (0.32 arcsec slit pixels), 384-pixel
    slit window (`SPCCDIY 56-167`, `SPCCDIX 128-895`), 112 wavelengths.
    Steps are 3.79 s apart.
  - **Onboard processing**: `SPBSHFT 1` (I halved), `BITCOMP1 1` / `BITCOMP2 4`
    (12-bit companding), `IMGCOMP 7` (12-bit JPEG), `QTABLE1 = QTABLE2 = 7`
    (JPEG quality 65). Keyword meanings come from the NAOJ "HINODE SOT Level-0
    FITS Keywords - SP" sheet.
  - **Quality**: `SAA = HLZ = OUT` and `PERCENTD = 100` for every file. No
    `BZERO`/`BSCALE`/`BLANK`.
- **Scope**: 10 complete maps on 10 distinct days in 2009, 2015, 2016 and 2017.
  Targets range from disk centre to about 700 arcsec.

  | map | files | XCEN, YCEN (arcsec) |
  |---|---|---|
  | 20091022_133131 | 156 | -464, 369 |
  | 20091025_133429 | 156 | 106, 145 |
  | 20150108_102836 | 140 | 75, 158 |
  | 20150113_143506 | 140 | -213, -178 |
  | 20151024_193017 | 140 | 161, 43 |
  | 20160428_061452 | 140 | 361, -2 |
  | 20160602_133503 | 156 | 587, -279 |
  | 20160610_140533 | 156 | 656, 189 |
  | 20160614_073522 | 156 | -23, 8 |
  | 20170502_133518 | 156 | -189, 229 |

- **Output**: 1,496 samples of 172,032 int16 values (344,064 bytes each),
  514,719,744 bytes in total. The download is 547,176,960 bytes, plus about
  330 KB of rights-evidence pages.

## Sample format

`samples/<id>/sotsp_l1_stokes_iquv_i16/<map>__<source stem>.i16`

Each sample is raw little-endian int16 in FITS order: wavelength varies
fastest, then slit pixel, then Stokes. Shape `[4, 384, 112]`, axes
`stokes_iquv, slit_pixel_y, wavelength`. The cube is kept whole; Stokes
components are not split into separate samples.

Missing values: there are none. Level 1 declares no `BLANK`, HAO drops slit
files with substantial packet loss, and `PERCENTD = 100` is required. Every
value is kept. Build and verify both apply the same value policy and fail on
any of:

- a Stokes I value `<= 0`, or a Stokes I median below 1000;
- a Q, U or V median more than 20 counts from 0;
- any plane with fewer than 64 distinct values.

Index rows carry the required fields plus the map, source key and filename,
SLITINDX/NSLITPOS, DATE_OBS, XCEN/YCEN, CCD temperature, per-Stokes
min/median/mean/max/distinct, and source and sample SHA-256.

## Decode

Pure standard-library Python:

1. Parse the 80-character header cards to `END` and skip to the next
   2880-byte boundary.
2. Read 112 x 384 x 4 big-endian int16 values (`>h`).
3. Write them unchanged as little-endian int16. There is no scaling, because
   the presence of `BZERO`/`BSCALE` is fatal.

Every pinned file is 365,760 bytes: 5 header blocks, 120 data blocks, and a
2-block `XTENSION = 'DUMP'` HDU (an onboard packet dump of about 1.2 KB). The
DUMP HDU is checked to end exactly at EOF and is not emitted.

Validation layers:

- `scripts/selftest.py` runs first in `build.sh`. It builds synthetic
  HAO-style files covering extreme values, byte-swap patterns, long headers
  and an axis-order probe. It also feeds negative cases that must be rejected:
  `BZERO`, `QTABLE1 2`, `NAXIS2 512`, `SAA IN`, missing DUMP, truncated or
  trailing bytes, `SPBSHFT 0`, `SPNINT 1`. During authoring both decoders also
  agreed byte-for-byte on a real 2015 file.
- `download.sh` runs `scripts/check_payload.py` on each file. It checks:
  - exact size, MD5 (= ETag) and SHA-1 (= `x-amz-checksum-sha1`);
  - the HDU chain and the full header regime;
  - `SLITINDX`/`NSLITPOS`/`DATE_OBS` against the pin.
- `scripts/build.py` re-checks those and adds whole-map completeness:
  - files = `NSLITPOS // 2`, with `SLITINDX` running 0..n-1;
  - slit-step gaps in (0, 6] s. The realized range is 3.78-5.28 s.
- `scripts/verify.py` imports neither build module. It uses its own card
  walker and regime table, a slice-based byte swap and struct statistics. It
  re-checks MD5/SHA-1 and byte-compares every sample. It also checks the index
  fields, manifest totals, payload uniqueness, the value policy, whole-map
  scope (10 maps, at least 4 years) and the cadence.

## Selection (`discover.sh`, authoring only)

`download.sh` never crawls the bucket; it fetches only the keys pinned in
`sources.tsv`. On 2026-11-30 the selection was resolved as follows:

1. One `delimiter=S` listing per day, 2006-11-01 to 2023-12-31: 6,270 days and
   31,925 maps. This rolls up each map's FITS keys but returns its
   `<map>_stksimg.save` object. That object's size is
   `overhead + nsteps * (88 * nslit + 36)` bytes, which gives the step count for
   a 384-pixel slit. The overhead is 6,012 bytes, or about 5,140 in later
   pipeline versions.
2. The 2,492 maps implying 30-260 steps were listed in full, and their first
   and last slit headers were range-read:
   - 318 fall in the fast-mode / 384-pixel / SPBSHFT 1 / BITCOMP 1,4 regime;
   - 106 of those are complete.
3. The regime chosen was `QTABLE 7/7` with `SPNINT 2`, for two reasons:
   - the `QTABLE 2/2` complete maps all have 200 steps;
   - the 1,649 `SPNINT 1` (0.8 s) maps are dominated by a repeated disk-centre
     program.
4. A fixed preference list (`PREFERENCE` in `scripts/discover.py`) picks one
   map per day and spreads the maps over years and targets. Each preferred map
   was deep-checked: every slit header read, SHA-1 HEADed, and the middle file
   decoded. All 10 passed (`select_report.json`).

Two limb maps were left out on purpose: 20150319_183251 and 20150320_040535,
at XCEN about 870-917. The far end of their slit reaches about 973 arcsec from
disk centre, i.e. off-limb sky, which does not belong in a family whose I must
stay positive.

## Rights

The HAO CSAC "Hinode/SP data DOIs" page
(https://www2.hao.ucar.edu/csac/csac-data/sp_dois, fetched 2026-11-30, sha256
`a87852339edd33d8...`) says:

> Hinode has an open data policy with the following Instructions for Hinode
> Data Users. Users of Hinode data are asked not to infringe on the specific
> topics identified as Ph.D. thesis research.

It asks users to cite the Level 1 DOI 10.5065/D6T151QF (B.W. Lites and K.
Ichimoto).

The NAOJ "Instruction for Hinode data users" page (fetched 2026-11-30, sha256
`a53f720fe1634d10...`) sets rules for writing papers with Hinode data:

1. include the standard acknowledgement;
2. cite the instrument papers;
3. tell the instrument PIs about PhD/Master thesis topics.

It calls them "rigid rules that you are expected to follow, although there is
no way of enforcing them". No other use restriction is stated.

The DataCite record for the DOI has an empty `rightsList`. This is an
open-data policy with requested attribution, **not a named license**. The NASA
basis is the same as for the accepted `nasa_heliocloud_iris_l1_fuv_frames_i16`:

- NASA is a Hinode partner;
- the files are served anonymously by NASA GSFC HelioCloud;
- the NASA SMD Science Information Policy treats mission data as "a public
  trust".

Hinode is JAXA-led, though, so the NASA policy is supporting context, not the
primary grant. `download.sh` re-fetches the three pages best effort.

Acknowledgement: "Hinode is a Japanese mission developed and launched by
ISAS/JAXA, with NAOJ as domestic partner and NASA and STFC (UK) as
international partners. It is operated by these agencies in co-operation with
ESA and NSC (Norway)." Also cite doi:10.5065/D6T151QF and Lites et al. 2013,
Sol. Phys. 283, 579.

## Novelty and caveats

- **Novelty**: new quantity. `novelty.py` finds no Hinode, Stokes-profile or
  spectropolarimetry family at any width, locally or downstream. The "stokes"
  hits are EHT visibilities, WMAP maps and Navier-Stokes CFD, all f32. The
  nearest local family is `nasa_heliocloud_iris_l1_fuv_frames_i16`. It comes
  from the same bucket, but it is a different mission and instrument, and it
  holds intensity-only far-UV CCD frames. Here, 3 of the 4 planes are signed,
  zero-centred polarization signals.
- **Onboard lossy compression**: the SP spectra were 12-bit companded and
  JPEG-compressed (quality 65) on board, then calibrated back to int16 by HAO.
  The values are therefore not raw ADC counts, and they carry a JPEG/companding
  footprint. Pinning one QTABLE/BITCOMP setting keeps that footprint identical
  across the family.
- **Concentration**: the maps are short (140-156 steps, about 9-10 min each).
  They come from small-FOV fast-map programs: 2009 (2), 2015 (3), 2016 (4),
  2017 (1). Programs with longer maps are excluded only for size.
- **Calibration versions**: maps from different years went through different
  SP_PREP / calib_sbsp versions, recorded in the headers' HISTORY. The data
  unit is the same.
- **Not exhaustive**: the scan lists every day, but sizing maps from
  `stksimg.save` misses maps whose save-file overhead falls outside
  4,000-8,000 bytes.

## Run

```bash
bash staging/nasa_heliocloud_hinode_sotsp_stokes_iquv_i16/download.sh   # ~547 MB
bash staging/nasa_heliocloud_hinode_sotsp_stokes_iquv_i16/build.sh
bash staging/nasa_heliocloud_hinode_sotsp_stokes_iquv_i16/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/nasa_heliocloud_hinode_sotsp_stokes_iquv_i16/`.
