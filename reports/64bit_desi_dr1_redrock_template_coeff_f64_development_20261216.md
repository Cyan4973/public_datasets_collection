# DESI DR1 Redrock template-coefficient float64 development

## Outcome

Accepted `desi_dr1_redrock_template_coeff_f64` from the DESI Data Release 1 spectroscopic production `iron` (main survey, dark program, healpix tree).

This family is distinct from the accepted `desi_dr1_coadd_dark_flux_f32` recipe. That recipe keeps the calibrated coadded flux spectra (float32 image HDUs of `coadd-*.fits`). This recipe keeps the fitted numerical parameters of the Redrock redshift fitter: the linear coefficients of the best-fit spectral template for every target, from the `REDSHIFTS` table of `redrock-*.fits`. The source files, quantity and width all differ.

## Source and rights

- Source: `https://data.desi.lbl.gov/public/dr1/spectro/redux/iron/healpix/main/dark/<group>/<healpix>/redrock-main-dark-<healpix>.fits`
- Selection: 2,000 evenly spaced picks (`floor(i*13494/2000)`) from the sorted list of all 13,494 main/dark healpix, covering 219 of 223 groups. The list is pinned in `pinned_healpix.tsv`, whose SHA-256 (`457591f4…8aa2`) is pinned in `download.sh`.
- Downloaded: 2,000 whole redrock files (1,690,709,760 bytes) and 2,000 per-directory `redux_iron_healpix_main_dark_<grp>_<hp>.sha256sum` files (1,512,376 bytes).
- Integrity: every file is checked against its published SHA-256. Whole files are fetched because redrock files carry no FITS CHECKSUM/DATASUM cards, so a partial range fetch could not be checked against any upstream digest.
- License: CC BY 4.0. The DR1 `LICENSE.md` says "The Dark Energy Spectroscopic Instrument (DESI) data are licensed under the Creative Commons Attribution 4.0 International License … for any purpose, including commercially." Credit: DESI Collaboration et al. (2025), arXiv:2503.14745, plus the DESI acknowledgment text. `download.sh` re-checks the statement.

## Shape and conversion

Each natural record is one healpix redrock file. A sample is that file's `REDSHIFTS.COEFF` column (TFORM `10D`, no TSCAL/TZERO): an `NTARGET x 10` matrix, row-major, in file row order. The big-endian float64 values are byte-swapped to little-endian bit-exactly. No rows are dropped and no FITS padding is kept.

The COEFF offset is derived per file by summing the TFORM widths, and the sum must equal NAXIS1 (40 bytes into a 170-byte row in iron). Every HDU is walked to the exact end of file. The primary header must have HPXPIXEL, SURVEY=main, PROGRAM=dark, HPXNSIDE=64 and RRVER 0.17.x.

Redrock slot usage, keyed on (SPECTYPE, SUBTYPE); unused slots must be exact 0.0, and any other pair is fatal:

| SPECTYPE / SUBTYPE | NCOEFF |
|---|---|
| GALAXY | 10 |
| QSO (HIZ, LOZ) | 4 |
| STAR (A, B, F, G, K, M, WD) | 5 |
| STAR CV | 3 |

Only COEFF is emitted. Z, ZERR, CHI2, DELTACHI2 and the other columns are read for validation only.

## Accepted output

- Source files validated: 2,000 (1,913,614 target rows)
- Primary series: 1 (`desi_redrock_coeff_f64`)
- Primary samples: 2,000
- Primary values: 19,136,140
- Primary bytes: 153,089,120
- Minimum sample: 10 values (a single-target healpix)
- Median sample: 6,860 values
- Maximum sample: 30,770 values
- Rows by class:
  - GALAXY: 1,607,501
  - QSO: 237,400 (HIZ 149,716, LOZ 87,684)
  - STAR: 68,713 (F 14,419, G 28,530, K 14,215, M 8,103, WD 2,316, A 909, B 188, CV 33)
- Exact zeros: 10.65% of values (the most common value; all of them sit in documented padding slots or failed-fit rows). All-zero rows: 27,028 (1.41%). Rows with nonzero ZWARN: 544,822, all kept.
- Strict v2: verdict OK
  - own best_bf 1.256 (`zl.sparse_num`), gap_pct -1.45
  - nearest family `metisse_helium_star_eep_track_f64` at fdist 0.2645
  - no redundant series, sibling clones, fill warnings or interleave warnings
- Aggregate decoded SHA-256 (index order): `92489c85a53aabc6d25d59d1446fcc81d2db34fcecd975349852ead0b21caf76`

## Judge checks

- **Mechanics:** ran `gate.py` myself: PASS, no warnings. Ran `verify.sh` myself: ok in 19 s, all 2,000 samples byte-compared against the independent decoder, source SHA-256 rechecked, totals match the manifest.
- **Independent decode:** a fixed-offset decode of healpix 26413 (row length 170, offset 40, 740 rows) matches the built sample byte for byte. `build.sh` and `verify.sh` make no network calls.
- **Bytes** (432,132 sampled nonzero values):
  - None is float32-representable and every value is distinct, so the doubles are full-mantissa and 64-bit is native, not widened.
  - There are no negative zeros. log10|x| spans -5 to 5.
  - Per-slot medians fall from 52 (slot 0) to 3 (slot 9).
  - The largest values (up to 1.87e6) are native Redrock outputs for poor-data fits (ZWARN 2560 and 2053).
  - No duplicate sample hashes.
  - GALAXY share is 73-90% at the 5th-95th percentile, so samples are homogeneous with one another.
- **Interleave:**
  - The strict_v2 screen only covers lags 2-8. I computed its median |Δ| ratio at lags 2-12: lag 10 gives 1.19, against the 0.50 warning threshold, so the row period is only a mild dip.
  - COEFF is one source vector field of same-unit template amplitudes. Accepted coefficient families keep the coefficient axis in native order (VMEC++ Fourier matrices, WMP curvefit tensors, DE440s Chebyshev records).
  - Splitting by slot would mix GALAXY-PCA, QSO-PCA and STAR-archetype meanings, so the native matrix is the right representation.
- **Rights:** read the downloaded `LICENSE.md` and confirmed it against the live page. A grep for credential patterns across all scripts found nothing.
- **Novelty:**
  - `novelty.py --url` matches only the 32-bit DESI coadd-flux recipe, which reads different files for a different quantity.
  - The breadth-key search finds 0 matches and the vocabulary has no comparable type.
  - Labelled `new_quantity`: coefficient families already exist at 64-bit, but no spectral-template fit coefficients do.
