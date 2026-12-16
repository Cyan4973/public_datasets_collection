# NuSTAR extendable-mast laser-metrology aspect solutions (float64)

NuSTAR's two X-ray optics sit at the end of a 10 m deployable mast. The mast
flexes thermally over each orbit, and an onboard laser-metrology system (two
lasers on position-sensitive detectors, PSD0/PSD1) measures that flexure. The
NuSTARDAS task `numetrology` turns the measurement into a per-observation
**mast aspect solution**, `event_cl/nu<obsid>_mast.fits.gz`, table
`MAST_ASPECT`:

| column | TFORM | content |
|---|---|---|
| TIME | 1D | s since 2010-01-01 TT |
| T_FBOB | 3D | translation focal-plane bench to optics bench (mm): x, y, z |
| Q_FBOB | 4D | rotation quaternion: x, y, z, w |

## What is emitted

The recipe emits three primary float64 series, one sample per observation, with
every row in stored order, copied bit-exact (big-endian to little-endian):

| series | source | typical range |
|---|---|---|
| `mast_t_fbob_x_mm_f64` | T_FBOB[0] | about -3 .. +3 mm |
| `mast_t_fbob_y_mm_f64` | T_FBOB[1] | about 157 .. 163 mm |
| `mast_q_fbob_z_f64` | Q_FBOB[2] | about 0.002 .. 0.005 |

These columns are not emitted:
- T_FBOB z is the constant 10545.8768 mm.
- Q_FBOB x and Q_FBOB y are exactly 0.
- Q_FBOB w equals sqrt(1 - qz^2) to machine precision.
- TIME is a 0.25 s clock.

verify.sh checks the first two facts on every file.

The values are the native pipeline float64 product. They are not float32-exact
(0% round-trip) and are not integer codes, so float64 is the honest width. The
pipeline derives them from the float32 PSD spot positions through the CALDB
metrology geometry. The series sit on a sample-and-hold lattice: each file has
tens of thousands of distinct doubles, with repeats wherever the solution is
held. x, y and qz change on the same rows, but they are three different degrees
of freedom. A linear fit of qz on (x, y) gives R^2 of only 0.43 to 0.96, and the
10-file Strict v2 prototype found no sibling clones and no redundant series
(verdict OK; nearest fdist: x 0.10, qz 0.14, y 0.29).

## Selection (discover.py → sources.tsv)

- The archive (11,117 obsids, cycles 00-12) mixes cadences:
  - 0.0625 s files with METSTATE 0 (nearly all of cycles 00-05)
  - a few 1 s files
  - 0.25 s files with METSTATE 6 (NuSTARDAS v2.x products, cycles 06-12 and
    reprocessed older obsids)
- The 0.0625 s files have a different repeat structure, so one cadence is
  pinned: **0.25 s**.
- Strata: 16 per cycle for cycles 06-12 and 3 per cycle for cycles 00-05. Each
  stratum takes the first obsid that passes a 32 KiB prefix probe:
  - schema matches
  - 10,000 to 200,000 rows
  - at least 99% of TIME steps at 0.25 s
  - layout matches
  - target not already selected
- Result: 119 observations of 119 distinct targets, DATE-OBS 2020-2026, with
  10,799 to 196,799 rows per file (median 21,599).
- Totals: 9,441,859 rows per series, 28.3 M primary values, 226.6 MB primary
  bytes. The download is 99.2 MB.

The screener suggested 300-500 obsids at about 60 MB. That assumed every mast
table holds about 14,400 rows, which is only true of short calibration
pointings. Science files at 0.25 s hold up to about 800k rows. Taking 300-500
whole observations would give 1-2 GB of primary output, and keeping only short
files would bias the set toward calibration and solar stubs. The recipe
therefore takes 119 whole observations with a 200k-row cap per file. The cap is
a selection bound only: no file is cut.

## Scripts

- `download.sh` fetches the license and policy pages and checks the CC0 and
  HEASARC sentences. It then fetches the 119 pinned files (resumable curl), and
  `scripts/check_payload.py` validates each one: FITS CHECKSUM/DATASUM of every
  HDU, schema, pinned size, NAXIS2 and DATASUM, cadence, layout, and physical
  ranges.
- `build.sh` (`scripts/build.py`) re-checks each local file and its SHA-256,
  writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/verify.py`) runs its own FITS decoder, independent of
  the build helpers. It re-derives every sample byte-for-byte and checks the
  index fields, min/max, manifest totals, floors and degeneracy rules
  (at least 1,000 distinct values, modal share at most 20%, no duplicates).

## License

The NASA SMD data license (https://science.data.nasa.gov/about/license) says
that data from NASA-led missions, "including observations, engineering,
calibration, and auxiliary data", are licensed as **CC0**. NuSTAR is a NASA SMEX
mission led by Caltech and managed by JPL. HEASARC adds: "HEASARC materials are
all available freely for your use."
