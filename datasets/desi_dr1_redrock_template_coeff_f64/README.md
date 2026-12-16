# DESI DR1 Redrock template coefficients (main/dark, per healpix), float64

Redrock is the DESI redshift fitter. For every spectroscopic target it fits
linear combinations of spectral templates over a redshift grid. The
`REDSHIFTS` table (HDU 1) of each `redrock-main-dark-<healpix>.fits` file
stores the best fit's linear coefficients in the `COEFF` column (`10D`, so 10
big-endian doubles per target). This recipe collects that column only.

- Source: DESI Data Release 1, production `iron`, main survey, dark program,
  healpix tree (nside 64, nested):
  <https://data.desi.lbl.gov/public/dr1/spectro/redux/iron/healpix/main/dark/>
- License: CC BY 4.0
  (<https://data.desi.lbl.gov/public/dr1/LICENSE.md>). Cite DESI
  Collaboration et al. (2025), arXiv:2503.14745, and include the
  acknowledgment text from <https://data.desi.lbl.gov/doc/acknowledgments/>.
- Natural record: one redrock file, which covers one healpix. Sample =
  `NTARGET x 10` little-endian float64, row-major, in file row order.
- Series: `desi_redrock_coeff_f64` (one primary series). Z, ZERR, CHI2 and
  DELTACHI2 are deliberately not emitted.

## Slot usage

Redrock 0.17.0 with redrock-templates 0.8 uses `NCOEFF` slots per class
(and, for STAR, per SUBTYPE):

| SPECTYPE / SUBTYPE              | NCOEFF | COEFF slots written as exact 0.0 |
|---------------------------------|--------|----------------------------------|
| GALAXY                          | 10     | none                             |
| QSO (HIZ, LOZ)                  | 4      | 5-10                             |
| STAR (A, B, F, G, K, M, WD)     | 5      | 6-10                             |
| STAR CV (cataclysmic variable)  | 3      | 4-10                             |

The STAR/CV exception came to light in the first download run: 33 of the 2,000
files each contain at least one STAR/CV row with NCOEFF 3, and the original
STAR=5 rule rejected them. A scan of the 1,967 files that passed
(1,873,658 rows) found every other subtype at the slot count shown above.
Build and verify key the expected NCOEFF on (SPECTYPE, SUBTYPE) and fail on
any pair not in this table.

The native GALAXY/QSO/STAR row mix of each file is kept. It is the natural
content of a redrock file, not a bundle of files. In the 13-file pilot it was
84% GALAXY, 11% QSO and 5% STAR rows, with 10.3% exact zeros overall and 1.3%
of rows all zero (failed or no-data fits).

## Realized output (build of 2026-12-15)

- 2,000 samples, 19,136,140 float64 values, 153,089,120 bytes; 1,913,614
  target rows. Values per sample: min 10 (a single-target healpix), median
  6,860, max 30,770.
- Rows by class: GALAXY 1,607,501 (84.0%), QSO 237,400 (12.4%; HIZ 149,716,
  LOZ 87,684), STAR 68,713 (3.6%; CV 33).
- Exact zeros: 10.65% of values, which is also the most common value.
  All-zero rows: 27,028 (1.41%). Rows with nonzero ZWARN: 544,822 (kept).
- Downloads: 2,000 redrock files (1,690,709,760 bytes) plus 2,000 sha256sum
  files (1,512,376 bytes).
- zlsim strict_v2 gate: verdict OK. Own best ratio 1.256 (`zl.sparse_num`).
  The nearest family by feature distance is
  metisse_helium_star_eep_track_f64 at fdist 0.2645 (threshold 0.15). The
  only neighbour with compression data is tr_ood branch_power_flow_f64
  (fdist 0.266, d_bf 0.017). The three families the screener named (PDS
  gravity harmonics, NAIF DE440s SPK coefficients, WMP multipole curve fits)
  are not among the nearest neighbours.

## Selection

`discover.sh` lists all 223 group directories (13,494 healpix on 2026-12-15).
It takes 2,000 evenly spaced entries from the globally sorted healpix list
(`floor(i*13494/2000)`), covering 219 groups, and writes
`pinned_healpix.tsv`. The SHA-256 of that file is pinned in `download.sh`.

## Integrity

Redrock files carry no FITS `CHECKSUM`/`DATASUM` cards. A byte-range fetch of
only the REDSHIFTS HDU (about 20% of each file) therefore could not be checked
against any upstream digest. Instead, `download.sh` fetches whole files
(0.05-2.4 MB each, about 1.8 GB in total) together with each directory's
published `redux_iron_healpix_main_dark_<grp>_<hp>.sha256sum` file, then
checks:

- the published SHA-256 of every file
- the FITS structure, walked HDU by HDU to the exact end of file
- the primary header: `HPXPIXEL`, `SURVEY=main`, `PROGRAM=dark`,
  `HPXNSIDE=64` and `RRVER 0.17.x`
- the HDU 1 header: `EXTNAME=REDSHIFTS` and `TTYPE COEFF` / `TFORM 10D`. The
  COEFF byte offset is derived by summing the TFORM widths, and the sum must
  equal `NAXIS1`.
- every row: `SPECTYPE`/`SUBTYPE`/`NCOEFF` must match the slot table above,
  and the padding slots must be exact zeros

Invalid files are deleted, so a re-run refetches only those.

## Conversion

Big-endian float64 values are byte-swapped to little-endian, so every bit
pattern is preserved. Index min/max are taken from the stored values.
`verify.sh` re-decodes every file with an independent header reader and an
`array.byteswap` path, then byte-compares the result against the built
samples.

## Scripts

- `discover.sh`: run at authoring time to build the pins; not called by the
  other scripts
- `download.sh`: license check, liveness probe, 4-worker fetch
  (`scripts/fetch_one.sh`), then `redrock_coeff.py validate-all`
- `build.sh`: `redrock_coeff.py build`; writes the samples, `samples.jsonl`
  and `filtered/<id>/ingest_stats.json`
- `verify.sh`: `scripts/verify_coeff.py`
