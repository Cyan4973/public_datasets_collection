# Chandra ACIS-S aspect solution pointing float64 development

## Outcome

Accepted `cxc_chandra_acis_aspect_solution_pointing_f64`. It holds Chandra's ground-reconstructed telescope pointing, taken from the `ASPSOL` table of the Level-1 aspect solution files (`pcadf*_asol1.fits.gz`) in the Chandra Data Archive.

The corpus had no Chandra or X-ray telescope aspect material at any width, locally or downstream. The nearest family in concept is `naif_mro_sc_bus_attitude_ck_f64`: CK-interpolated quaternions and rates of a Mars orbiter. This recipe holds something different: sky-frame RA/Dec/roll angles in degrees, tracing the commanded ACIS Lissajous dither and slow drift around a fixed target, at 0.25625 s cadence. The novelty kind is `new_source`, because the spacecraft-attitude modality already exists through MRO. The measured zlsim breadth is OK: the nearest family is `capella_cphd_arp_vel_ecef_f64` at distance 0.1194, compression loss 0.363.

## Source and rights

- Source: Chandra Data Archive public tree, `https://cxc.cfa.harvard.edu/cdaftp/byobsid/<obsid%10>/<obsid>/primary/pcadf<obsid>_<iii>N<vvv>_asol1.fits.gz`, current CXC reprocessing (DS10.x).
- Selection: HEASARC `chanmaster` via TAP. The query is `cycle=20`, `detector='ACIS-S'`, `grating='NONE'`, `status='archived'`, exposure 20-60 ks, ordered by ObsID, and returns 303 ObsIDs. The first 103 were header-checked. Three were skipped: 21176 had dither off, and 21393/21394 were at offset SIM_Z -206.2 mm. 100 were kept (21154..21697), each with exactly one asol1 file.
- Download: 100 files, 737,691,901 bytes. Each file's size, SHA-256, NAXIS2 and DATASUM are pinned in `sources.tsv`.
- License: CC0 1.0 under the NASA SMD data policy. Data "provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data", unless the file is marked with a restrictive notice, and the asol1 headers carry none. The CXC acknowledgment ("This research has made use of data obtained from the Chandra Data Archive provided by the Chandra X-ray Center (CXC).") is a request, not a condition.

## Shape and conversion

One natural record is one ObsID's aspect solution file, and one file is one sample. The primary sample is the file's N x 3 array of `ra`, `dec` and `roll` (TTYPE14-16, FITS `1D`, TUNIT deg, bytes 56..80 of each 124-byte row). The samples are written row-major as little-endian IEEE-754 float64. These are bit-exact byte-swapped copies of the stored doubles: no re-centring, unwrapping, rounding or unit change.

`time` (TTYPE1) is emitted as an auxiliary series only. Two column groups are deliberately not emitted. `q_att` is the same attitude in another representation. The float32 error, bias and alignment columns would become a width mirror if widened.

Integrity runs at several stages:
- download.sh checks the pinned size and SHA-256, the gzip CRC, the exact 20-column TTYPE/TFORM layout, and the regime keywords (OBS_ID, GRATING NONE, OBS_MODE POINTING, DATACLAS OBSERVED, SIM_Z at ACIS-S, PITCHAMP/YAWAMP > 1e-3 deg). It also checks the pinned NAXIS2 and DATASUM against a DATASUM recomputed over the data unit.
- Build and verify both treat the following as fatal: non-finite values, non-increasing time, out-of-domain angles, pointing more than 0.1 deg off nominal, constant components and duplicate samples.

## Accepted output

- Files / ObsIDs: 100 / 100 (21154..21697)
- Rows: 12,782,139; every dt is 0.25625 s; 0 time gaps
- Primary series `chandra_asol_mnc_ra_dec_roll_f64`: 100 samples, 38,346,417 values, 306,771,336 bytes
- Sample size: 78,525 to 227,049 rows (235,575 to 681,147 values), median 353,338.5 values
- Auxiliary series `chandra_asol_time_f64`: 100 samples, 102,257,112 bytes (not counted)
- Largest pointing offset from RA_NOM/DEC_NOM: 22.6 arcsec
- Targets: 81 distinct nominal positions, Dec from -86.6 to +85.7 deg

## Judge checks

- `python3 tools/autocollect/gate.py staging/cxc_chandra_acis_aspect_solution_pointing_f64`: PASS, no warnings.
- `bash staging/.../verify.sh`, run by me: PASS. Independent re-decode of all 100 files, byte-for-byte sample equality, index, manifest and stats agree, 0 gaps.
- Raw FITS check with my own reader (pcadf21154): column layout and offsets confirmed. Row 0 `>3d`@56 equals the first emitted triple exactly. |q_att| is 1.0. No COPYRIGHT, LICENSE, RESTRICT or PROPRIET card in any header.
- Byte inspection of 7 samples, including both near-pole targets:
  - full 52-bit mantissa use, with all 256 low-byte values;
  - every row distinct;
  - dither spans of 20-60 arcsec (390-480 arcsec in RA/roll near the poles, from the cos(dec) factor);
  - no fill.
- Interpolation test, prompted by the HISTORY entry `asp_solve n_step=5 polint_order=2`: third differences are as large as first differences, with no modulo-5 phase structure. Per-step noise is genuine and there are no piecewise-polynomial artifacts.
- Repeat targets (LMC N132D x6, Sgr A* x4) are distinct epochs with different roll angles. The 100 sample SHA-256s are distinct.
- Network and credentials: build.sh, build.py, selftest.py and verify.sh contain no network calls. No credentials anywhere. The PI name and proposal title in the headers are not emitted.
- License: I read the NASA SMD license page and the CXC acknowledgment page myself. Twelve accepted recipes use the same CC0 basis.
- `novelty.py` (URLs, terms, breadth keys, vocabulary): no Chandra, CXC or X-ray aspect family exists. The only related local family is `naif_mro_sc_bus_attitude_ck_f64`, a different archive and representation.
