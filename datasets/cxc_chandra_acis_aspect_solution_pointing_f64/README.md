# Chandra ACIS-S Level-1 aspect solutions: MNC-frame RA/Dec/Roll, float64

This recipe collects Chandra's ground-reconstructed telescope pointing. The
source is the `ASPSOL` table of the Level-1 aspect solution files
(`pcadf*_asol1.fits.gz`) in the Chandra Data Archive. Each file holds one
ObsID's Kalman-filter aspect solution, one row every 0.25625 s. The emitted
values trace the ACIS Lissajous dither (8 arcsec amplitude, periods of about
1000 s and 707 s) plus slow pointing drift around the target.

| series | role | per sample | content |
|---|---|---|---|
| `chandra_asol_mnc_ra_dec_roll_f64` | primary | N x 3 | `ra`, `dec`, `roll` of the MNC frame (deg), FITS `1D` |
| `chandra_asol_time_f64` | auxiliary | N | `time` (s since 1998-01-01 TT), alignment only |

One sample is one asol1 file, i.e. one ObsID's aspect interval: 78,525 to
227,049 rows, with a median of 117,780 rows. The values are bit-exact
byte-swapped copies of the stored big-endian doubles. They are not
re-centred, unwrapped or rounded, so absolute RA/Dec differ by target.

Realized scope (pinned in `sources.tsv`): 100 files from 100 ObsIDs
(21154..21697), 12,782,139 rows. That is 38,346,417 primary values
(306,771,336 bytes) plus 102,257,112 auxiliary bytes. The download is
737,691,901 bytes.

## Source and rights

- Files: `https://cxc.cfa.harvard.edu/cdaftp/byobsid/<obsid % 10>/<obsid>/primary/pcadf<obsid>_<iii>N<vvv>_asol1.fits.gz`,
  the archive's current reprocessing. The server sends them with
  `Content-Encoding: x-gzip`, and download.sh keeps the gzip bytes as they
  arrive (no `--compressed`).
- License: NASA SMD data policy (https://science.data.nasa.gov/about/license):
  "Unless the data file is marked with a restrictive notice or license, data
  that is provided from a NASA-led mission ... including observations,
  engineering, calibration, and auxiliary data are licensed as Creative
  Commons Zero ... There are no restrictions on the usage of these data."
  Chandra is a NASA mission, operated by SAO/CXC. The asol1 files are
  pipeline engineering/auxiliary products with no restrictive notice, and all
  selected ObsIDs are public (`status = archived`). The CXC acknowledgment
  page (https://cxc.cfa.harvard.edu/cda/acknowledgment.html) *asks* for
  "This research has made use of data obtained from the Chandra Data Archive
  provided by the Chandra X-ray Center (CXC)." The same CC0 basis is used by
  12 accepted NASA-mission recipes.

## Selection (`discover.sh` -> `sources.tsv`)

1. HEASARC `chanmaster` via TAP: `cycle=20`, `detector='ACIS-S'`,
   `grating='NONE'`, `status='archived'`, `exposure` 20-60 ks,
   `ORDER BY obsid`. This returns 303 ObsIDs (2026-11-30). One cycle, one
   instrument configuration and a bounded exposure keep the material in one
   regime.
2. Walk the ObsIDs in order. Read each `primary/` listing and keep every
   `pcadf<obsid>_*_asol1.fits.gz` (several `_00N` interval files would each
   become a sample; all 100 kept ObsIDs have exactly one).
3. Read each file's headers with a small range GET and check them:
   - the exact ASPSOL layout: NAXIS1=124, 20 columns, TTYPE/TFORM as expected,
     ra/dec/roll in deg, DTASPSOL=0.25625;
   - OBS_ID, GRATING=NONE, OBS_MODE=POINTING, DATACLAS=OBSERVED;
   - SIM_Z in [-200, -180] mm. This is the ACIS-S focal position, and the
     only way to identify the detector, because asol1 DETNAM is blank;
   - PITCHAMP and YAWAMP > 1e-3 deg (dither on).
4. Stop at 100 ObsIDs. Three ObsIDs failed the checks and were skipped
   (`discover.log`):
   - 21176: dither essentially off (1.8"/2.8" observed amplitude);
   - 21393 and 21394: SIM_Z = -206.2 mm, an offset focal position.

PITCHAMP/YAWAMP are *observed* peak excursions, including drift. In the 100
kept files they spread continuously from 7" to 81", with no gap that would
separate regimes, so the selection applies no amplitude band beyond the
dither-on check.

Why only 100 of the 303: 100 files give about 307 MB of primary data, well
above the ~100 MB that downstream selection draws per family, and keep the
download under 0.75 GB.

## Integrity and missing values

- `download.sh` checks every file before accepting it:
  - the pinned gzip size and the full gzip decode (CRC);
  - the header layout and regime keywords;
  - the pinned NAXIS2 and DATASUM;
  - a **recomputed FITS DATASUM** over the ASPSOL data unit, which checks the
    decoded table against the archive's own checksum;
  - any trailing HDUs or padding, which must parse cleanly.

  It writes per-file SHA-256 values to `downloads/<id>/checksums.sha256`. The
  `sha256` column of `sources.tsv` was filled from the realized download of
  2026-11-30 and is enforced by download.sh, build.sh and verify.sh.
- The ASPSOL table has no fill convention for these columns. Build and verify
  both treat the following as fatal: non-finite values, non-increasing time,
  angles out of domain, pointing more than 0.1 deg from `RA_NOM/DEC_NOM`,
  and constant components. Time gaps (dt > 1.5 x 0.25625 s) are counted in
  `filtered/<id>/file_stats.json`, and the rows are kept as stored.

## What is not emitted, and why

- `q_att` (4D): the spacecraft-frame quaternion. It is the same attitude as
  ra/dec/roll in another representation, related to it by the small
  dy/dz/dtheta alignment terms, so it would duplicate content. It is also
  the column closest to the accepted `naif_mro_sc_bus_attitude_ck_f64`
  quaternions.
- The 1E (float32) error, bias and alignment columns: they are float32, and
  widening them to f64 would be a gratuitous mirror.

## Scripts

- `discover.sh` / `scripts/discover.py`: re-resolve the selection (metadata
  requests only).
- `download.sh` / `scripts/download_check.py`: resumable fetch and semantic
  validation.
- `build.sh` / `scripts/build.py`: runs `scripts/selftest.py` first. The
  self-test builds a synthetic FITS file with multi-block headers, padding and
  a trailing HDU; it checks DATASUM, the byte offsets and the LE output, and
  checks that layout changes, NaN, corruption, truncation and off-target rows
  are rejected. The build then decodes the files and writes the samples, the
  index and `file_stats.json`.
- `verify.sh`: an independent FITS/struct reader, which does not import the
  build modules, re-derives every sample byte for byte and checks the index,
  the manifest counts, the floors and the stats.

Novelty: no Chandra or X-ray-telescope aspect material exists in the corpus at
any width (`novelty.py`). The nearest family is spacecraft attitude
(`naif_mro_sc_bus_attitude_ck_f64`, quaternions and rates of a Mars orbiter).
This recipe's signal is different: angles in degrees around a fixed sky
position, with a Lissajous dither at 0.256-s cadence.
