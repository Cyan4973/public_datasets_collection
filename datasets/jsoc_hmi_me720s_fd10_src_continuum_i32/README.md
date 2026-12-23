# SDO/HMI full-disk Milne-Eddington source-function continuum S0 (hmi.ME_720s_fd10 src_continuum), int32

The Stanford JSOC series `hmi.ME_720s_fd10` holds the full-disk VFISV
Milne-Eddington inversion of SDO/HMI 720 s full-Stokes filtergrams (Fe I
617.3 nm). Every record carries one 4096 x 4096 image per fitted parameter.
This recipe collects only the `src_continuum` segment: the source-function
continuum term S0, in DN/s, of the Milne-Eddington atmosphere
S(tau) = S0 + S1 * tau. It is stored as one series, `src_continuum_code_i32`.

One sample is the `src_continuum` file of one record: a whole 4096 x 4096 CCD
image in FITS storage order (CCD x fastest, first FITS row first). Images are
never tiled, cropped, resampled or remapped. The stored int32 codes are kept
bit for bit as little-endian int32. Physical S0 = 0.1 x code DN/s; BSCALE is
documented but **not applied**. The FITS BLANK INT_MIN (-2147483648) stays in
place on every off-limb pixel.

## Scope

| item | value |
|---|---|
| series | `src_continuum_code_i32`, int32 little-endian |
| samples | 14 whole images, 67,108,864 bytes each |
| total | 939,524,096 bytes (cap 1,000,000,000) |
| download | 326,407,680 bytes (14 RICE_1 FITS files, 21.5-24.7 MB) |
| epochs | 00:00:00 TAI, day 1 of every 9th month 2017-01 .. 2026-10 (day 2 for 2017-01 and 2019-04) |
| regime | INVCODEV `vfisvcombine FD10 2013 Apr. 30; uses time-dependent HMI filter phase maps`, CODEVER4 `vfisv.c,v 1.36 2017/10/20` |
| quality | QUALITY 0x00000000 on every record |

The epochs (sources.tsv) are 2017-01-02, 2017-10-01, 2018-07-01, 2019-04-02,
2020-01-01, 2020-10-01, 2021-07-01, 2022-04-01, 2023-01-01, 2023-10-01,
2024-07-01, 2025-04-01, 2026-01-01 and 2026-10-01. The 9-month stride cycles
through all four seasons, so the set covers the annual range of the apparent
solar radius (R = 1872-1937 px) and of the B0 angle. It spans the 2019-2020
solar minimum and the cycle-25 maximum.

### Why 2017-2026 and not 2010-2026

The series starts in 2010-04, but three VFISV builds produced it:

| records | INVCODEV | CODEVER4 (vfisv.c) |
|---|---|---|
| 2010-04 .. 2016-04 (part) | `vfisv FD10 2012 Jun. 23` | 1.24 / 1.25 |
| 2010-04 .. 2016-04 (part) | `vfisv FD10 2013 Apr. 30; uses time-dependent HMI filter phase maps` | 1.33 |
| 2016-05 .. today | `vfisvcombine FD10 2013 Apr. 30; uses time-dependent HMI filter phase maps` | 1.36 |

Probes found the first two builds interleaved in the early years (for
example 2010-07 and 2014-04 on 1.33, 2011-10 and 2013-01 on 1.24/1.25). The
recipe keeps only the current build. discover.py, download.sh and verify.py
all require the single pinned (INVCODEV, CODEVER4) pair, so the series has one
processing regime. The 14 x 67 MB cap fits easily inside the 10.5 years
of that regime.

CALVER64 (the level-1 calibration version) changes once inside the pinned
set: 0x0000000000042012 up to 2020-10 and 0x0000000010042012 from 2021-07.
It is recorded per sample in the index. It is the same kind of change as the
one inside the accepted `jsoc_hmi_b720s_fulldisk_info_map_quality_word_u32`
epochs. Units, BSCALE, BLANK and the inversion code do not change.

## Realized output (build 2026-12-23)

| item | value |
|---|---|
| samples / bytes | 14 / 939,524,096 (one series) |
| valid codes, all images | 7,160 .. 351,268 (716-35,127 DN/s) |
| per-image mean of valid codes | 73,193 .. 107,842 (std 25,554 .. 50,555) |
| valid codes above 65535 | 50.0% .. 70.7% per image |
| distinct valid codes per image | 172,829 .. 216,406 |
| BLANK share per image | 29.77% .. 34.39% (well under the 80% fill warning) |
| valid pixels vs INVNPRCS | equal within 8 pixels on every image; valid / pi R^2 in 0.99999 .. 1.00000 |
| non-positive valid codes | 0 on every image |

The per-image mean drifts over the mission (HMI throughput and calibration
changes). The share of codes above 65535 goes from 0.71 in 2017 down to 0.50
in 2025-26 and back up to 0.63 in 2026-10. The lowest code (7,160, 2025-04-01)
sits on the disk and passes the limb-geometry checks, so it is most likely a
sunspot umbra.

Breadth: `zlsim.py gate` (Strict v2 engine) gives verdict STRONG with no
redundant series. best_bf is 1.94 (top op `zl.delta_int`), and the nearest
32-bit family is `nist_mds2_3979_evofinder_bullet_lea_x3p_height_f32` at
fdist 0.436 (clone threshold 0.15). The AIA synoptic, HMI Br and Kepler FFI
int32 families are not among the 10 nearest.

## Data facts from author-time probes

Rows of the pinned 2026-10-01 file were range-fetched and decoded (rows 0,
150, 151, 160, 300, 400, 1000, 1500, 2048, 2050, 2600, 3500, 3950, 3951 and 4095).
No full file was downloaded at author time.

- Header: ZBITPIX 32, RICE_1, BLOCKSIZE 32, BYTEPIX 4, ZTILE 4096 x 1,
  BLANK -2147483648, BZERO 0., BSCALE 0.1, DATASUM and CHECKSUM present. All 14
  pinned headers were checked at discovery (BSCALE, BZERO, BLANK, ZBITPIX,
  BYTEPIX, ZTILE2).
- On-disk codes ranged from 13,312 near the limb to 254,558 near disk
  centre, so 1,331-25,456 DN/s. In central rows, 72-76% of codes exceed 65535,
  so the series uses 17-18 significant bits. It is not a hollow 16-bit code.
- Neighbouring pixels scatter by about 5-10% (for example 169,978, 173,441,
  175,335, 175,888, 180,944 ... along row 2048). This is granulation plus
  inversion noise on a smooth limb-darkening profile.
- BLANK is exactly the off-limb region. The first and last non-BLANK pixel
  of each probed row lie 0.0-0.66 px inside R = RSUN_OBS / CDELT1 from
  (CRPIX1 - 1, CRPIX2 - 1). No interior BLANK was seen. pi R^2 = 11,358,640
  against INVNPRCS = 11,358,616 for that record.
- Expected BLANK share: about 30-33% of each image. That is well under the 80% fill
  warning.
- The pure-Python Rice decoder takes about 1-2 ms per 4096-pixel row. One
  image takes seconds, so build time is dominated by statistics. verify's
  byte-wise decoder is slower.

## Missing-value policy (build.py, verify.py; looser screen in check_payload.py)

- BLANK INT_MIN is kept verbatim in place. It must be exactly the off-limb
  pixels:
  - no non-BLANK pixel beyond R + 1 px;
  - BLANK inside R - 2 px at most 0.1% of that area;
  - valid count / (pi R^2) in [0.998, 1.002];
  - |valid - INVNPRCS| at most 0.1% of INVNPRCS;
  - all four corners BLANK.
- Non-positive on-disk codes (non-physical S0) are kept verbatim. More than
  0.1% of the valid pixels is fatal.
- The following are fatal as degenerate or hollow: fewer than 10,000 distinct
  valid codes, a BLANK share of 0.80 or more, fewer than 25% of valid codes
  above 65535, or (verify) a std/mean of 1% or less.
- A missing file, or a size, DATASUM or CHECKSUM that differs from
  sources.tsv, is fatal.

check_payload.py (run by download.sh before a file is accepted) does the full
decode, the header regime, the DATASUM/CHECKSUM pins, BLANK corners, a valid
count within 1% of INVNPRCS, and at least 25% of codes above 65535. It
deliberately leaves the tight geometry tolerances to build and verify, so a
borderline file is not deleted mid-download.

## Pipeline

1. `discover.sh` (author time only) runs one jsoc_info `rs_list` query
   over days 1-7 of the 14 target months. It then makes a paced HEAD and a
   5,760-byte header range GET per chosen file, and writes `sources.tsv`.
   download.sh never re-pins.
2. `download.sh` does the following:
   - checks the sha256 of `sources.tsv` and its invariants;
   - fetches evidence (best effort): the CC0 policy page, the series_struct
     JSON, and the arXiv abstracts 1404.1881 and 1403.3677;
   - runs one jsoc_info query to resolve the *current* SUMS paths. It is fatal
     if QUALITY, DATE, INVCODEV, CODEVER4, CALVER64 or INVNPRCS changed
     upstream. If the query fails it falls back to the pinned directories;
   - makes a one-byte liveness GET;
   - downloads with `curl -fL -C -` (stall-based speed limits, no
     `--max-time`) into `.part` files;
   - checks the pinned size and runs `check_payload.py`;
   - writes `fetch_status.tsv` with SHA-256 receipts.
3. `build.sh` runs `scripts/selftest.py`, then `scripts/build.py` (7
   processes), which writes the samples, `samples.jsonl` and
   `build_report.json`.
4. `verify.sh` runs `scripts/verify.py`. It does not import the builder.
   It has its own FITS card walker and checksum, and a byte-wise port of
   CFITSIO `fits_rdecomp`. It compares every row byte for byte, re-applies
   the policy, recounts the index statistics, and checks the scope, the
   regime, the manifest totals and the cap.

`selftest.py` encodes synthetic rows with a port of CFITSIO `fits_rcomp`.
The rows exercise every block code from -1 (constant, including BLANK runs)
through 0..24 to 25 (verbatim 32-bit differences), plus int32 wraparound.
Both decoders must return the input exactly and reject truncated or
over-long tiles. The selftest also builds a synthetic 4096 x 4096
tile-compressed FITS with a real FITS CHECKSUM, BSCALE 0.1 and a BLANK
off-limb mask. Both FITS paths must decode it identically, and both must
reject 7 header or checksum violations, among them BSCALE 1, BZERO 32768, a
missing BSCALE and BLANK 0. Finally it checks that the policy rejects 6
corruptions: non-BLANK pixels off-limb, a BLANK hole on the disk, negative
codes, a constant disk, codes below 65536 only, and an INVNPRCS mismatch.

## Novelty and relation to other HMI recipes

- `novelty.py --terms src_continuum ME_720s continuum Ic_720s` found no
  recipe, registry, downstream or downstream-registry entry for
  hmi.ME_720s_fd10 or for an HMI continuum or source-function product. Only
  this candidate's own ledger line matched.
- The other HMI families measure different quantities, and none of them
  reads a file of this series:
  - `nasa_heliocloud_sdo_hmi_dopplergram_i16`: LOS velocity;
  - `nasa_heliocloud_sdo_hmi_vector_br_i32`: radial field;
  - `jsoc_hmi_b720s_fulldisk_disambig_confid_codes_u8`: confidence codes;
  - `jsoc_hmi_b720s_fulldisk_info_map_quality_word_u32`: packed flag word;
  - `jsoc_hmi_sharp_patch_masks_u8`: patch masks.

  Some T_RECs coincide with info_map records (2020-10-01, 2023-10-01,
  2025-04-01, 2026-10-01). That recipe reads `hmi.B_720s` `info_map`, a
  different series and file. No source file is shared.
- Byte-level redundancy, measured at build time with `zlsim.py gate`
  (Strict v2), gives verdict STRONG. The nearest family has fdist 0.436
  (see Realized output). The expected neighbours
  `nasa_sdo_aia_synoptic_i32`, `nasa_heliocloud_sdo_hmi_vector_br_i32` and
  `mast_kepler_ffi_orig_raw_counts_i32` are not among the 10 nearest.
- Sibling segments of the same records are deliberately not bundled:
  `src_grad`, `field`, `inclination`, `azimuth`, `vlos_mag`, `dop_width`,
  `eta_0`, `damping`, `chisq`, the error and correlation maps,
  `conv_flag`, `qual_map` and `confid_map`.

## Rights

JSOC CC0 Notice (<http://jsoc.stanford.edu/JSOC_Data_Policy.html>):
"CC0-1.0 Creative Commons Zero v1.0 Universal. To the extent possible under
law the faculty and other employees of Stanford University ... have waived all
copyright and related neighboring rights to data stored and distributed from
JSOC data series names sdo.X, hmi.X, and aia.X". hmi.ME_720s_fd10 is an hmi.X
series. Credit NASA/SDO and the HMI science team. Cite Hoeksema et al. 2014
(Sol. Phys. 289, 3483), Centeno et al. 2014 (Sol. Phys. 289, 3531) and
Borrero et al. 2011 (Sol. Phys. 273, 267).
