# MolSSI Basis Set Exchange: Gaussian basis exponents and contraction coefficients (float64)

This recipe collects the numerical parameters of curated, literature-published
Gaussian-type-orbital (GTO) basis sets from the MolSSI Basis Set Exchange
(BSE). Families include Dunning cc-pVnZ/DK/DK3/X2C/PP, Ahlrichs def2/x2c,
Jensen pc-n, ANO-R/RCC, Dyall, Sapporo, Jorge, SARC, Koga, Lehtola HGBS,
Partridge, STO-nG, and others. Two primary series are emitted, each holding a
single homogeneous scalar:

| series | quantity | samples | values | bytes | median values/sample | families |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `bse_gto_exponents_f64` | primitive exponents alpha (bohr^-2) | 63 | 202,358 | 1,618,864 | 1,949 | 25 |
| `bse_gto_contraction_coefficients_f64` | contraction coefficients | 84 | 631,155 | 5,049,240 | 2,568 | 23 |

The two series are never interleaved. One sample is one BSE *component* data
file (`basis_set_exchange/data/<family>/<name>.<ver>.json`, schema_type
`component`). BSE assembles its user-facing basis sets from these files through
table and element files, which makes the component the deduplicated natural
record. Using components avoids the nested aug-/composite duplication of the
assembled basis sets.

## Source and license

- One pinned PyPI artifact, `basis_set_exchange-0.12-py3-none-any.whl`:
  40,139,376 bytes, sha256
  `8d20ea9075fa100bff28f7562333c1fc75c9723215ba4d498e05e6fa8e1594a8`, uploaded
  2026-02-19. The wheel ships the BSE data directory.
- The license is BSD-3-Clause. The repository README states "This project is
  released under the BSD 3-Clause license". The LICENSE (Copyright (c) 2020
  The Molecular Sciences Software Institute, Virginia Tech) is inside the same
  wheel at `basis_set_exchange-0.12.dist-info/licenses/LICENSE`, so it covers
  the distributed data objects directly. `download.sh` checks the text.

## Selection (orbital only, deduplicated)

1. `METADATA.json` lists 776 basis sets. The recipe keeps the 678 with
   `role = "orbital"` and resolves each at its `latest_version` through its
   table and element files. This yields 686 referenced component files.
   Auxiliary fitting sets (rifit, jkfit, optri, admmfit, ...) and stale
   versions are excluded. ECP sections (`ecp_potentials`) are never read.
2. Superseded components (per series, applied before eligibility). The
   resolution in step 1 records which atomic numbers Z each latest-version
   orbital set actually takes from each component (table -> element file ->
   `elements[Z].components`). A component is dropped from a series when less
   than 50% of its values (exponents, or coefficient entries) belong to such
   referenced elements (`superseded_component`). This removes old `bse_v0`
   files that survive only for a few elements, e.g. `pople/bse_v0/3-21G.0`
   (97% superseded; `pople/21G/3-21G.1` is kept) and
   `dunning/bse_v0/cc-pVDZ.0` (75%). Retained component files are always
   emitted whole; elements are never trimmed inside a component.
3. Per-series eligibility. Every retained component needs at least 1,000 values.
   - Exponents: the distinct share must be at least 0.5. This drops universal
     or replicated exponent lists such as UGBS, sigmaNZ, lehtola_emd, DFO and
     WTBS, where one list is repeated for every element (zlib ratios of
     2.5x to 51x).
   - Coefficients: the exact 0.0/±1.0 share must be at most 0.5, and the
     distinct share must be at least 0.25. This drops uncontracted sets whose
     coefficients are all 1.0, and STO-nG sets, whose universal contraction
     repeats for every element.
4. Near-duplicates: candidates are processed in order of descending value
   count, then path. Two rules apply, against each single already-kept
   component:
   - exact: at least 90% of the candidate's value multiset is inside the kept
     component (`near_duplicate_of`), e.g. DK/X2C recontractions that share
     exponents, and base sets contained in aug supersets;
   - rounded: take the candidate's non-placeholder values (exact 0.0 and ±1.0
     excluded; for exponents that is every value), round each with
     `float('%.3e' % v)` (4 significant digits), and skip when the multiset
     intersection with the kept component's rounded non-placeholder multiset
     is at least 80% of the candidate's non-placeholder count
     (`near_duplicate_rounded_of`). This catches re-transcriptions and
     siblings that differ in trailing digits: Sapporo original vs 2012,
     deMon2k DZVP-GGA vs DGauss DZVP, cc-pVQZ.1/cc-pV5Z vs bse_v0, DK vs
     non-DK, cc-pVQZ-X2C vs cc-pwCVQZ-DK3, dhf-QZVP(P) vs def2-QZVP, and the
     six `dunning_sf` `*_PT_*` coefficient samples vs their `*_FI_*` twins
     (relative differences around 1e-5);
   - subset pass: both rules above only test a candidate against components
     kept before it, so a final pass visits the kept components in ascending
     order of non-placeholder count, then path, and drops any whose rounded
     non-placeholder multiset is at least 80% inside another still-kept
     component (`near_duplicate_rounded_subset_of`). It removes coefficient
     samples that came first only because of extra exact-0.0 blocks:
     `cc-pwCVTZ-DK.0` (100% inside `cc-pVTZ-DK.0`) and Sapporo
     DKH3-QZP/TZP-2012 (inside DKH3-DZP-2012). It removes no exponent samples.
5. Lehtola HGBS sets come from one programmatic generator, so each series keeps
   at most one HGBS component (the largest). That component is about 10% of
   the exponent values.

Running this on all 686 components with the exact build code gives the
numbers in the table. The exponent series spans 25 BSE families; the largest
family shares are Dyall 16%, Lehtola HGBS 11%, Sapporo 9% and ANO 9%. The
coefficient series spans 23 families; the largest are ANO at 24%, DK3 at 18%
and X2C at 17% (the DK3 and X2C cc-pwCVnZ sets share exponents but carry
different recontractions).

`filtered/<id>/selection_stats.json` records every skip reason and, per
series, the cross-sample exact-repeat share: the fraction of non-placeholder
values whose exact value also occurs in another kept sample. It is 0.197 for
exponents (0.306 before the superseded and rounded rules) and 0.125 for
coefficients. No kept sample has 80% or more of its rounded non-placeholder
values inside another kept sample. The largest remaining pairwise overlaps
are 61-75% between members of one design series: Sapporo DZP/TZP/QZP-2012
exponents, def2-TZVP vs def2-mTZVPP, and ANO-RCC vs ROOS ANO-TZ-add.

## Conversion

Each decimal token is parsed with Python `float()` (correctly rounded to IEEE
binary64; Fortran `D` exponents are accepted). Values are concatenated in
stored order:
- exponents: element, then shell, then primitive;
- coefficients: element, then shell, then contraction row, then primitive.

Each sample is written as raw little-endian `<d`. A malformed or non-finite
token, a non-positive exponent, a non-GTO shell, or a ragged contraction row
is fatal.

## Width honesty

f64 is the native type of these parameters in the BSE library and in every
quantum-chemistry code. The source strings vary in precision. Among retained
exponent tokens, 64% have more than 7 significant digits. The modes are 11
digits (HGBS, Dyall), 9 digits, and 7 digits. The classic Dunning, Jensen and
Partridge sets have 4 to 7 digits. Those values are short decimals parsed to
binary64, not binary32-exact numbers. The full histogram is in
`selection_stats.json`, and the index records
`exponent_share_gt7_significant_digits` for each sample.

## Scale caveat

The whole BSE orbital population is small: all referenced components together
hold about 254K distinct exponent values. After deduplication, the recipe
exhausts the documented scope at about 6.7 MB of primary output. That clears
the floors comfortably (median 1,949 and 2,568 values per sample), but it is
modest in absolute size.

## Running

```bash
bash staging/molssi_bse_gaussian_basis_exponents_coefficients_f64/download.sh
bash staging/molssi_bse_gaussian_basis_exponents_coefficients_f64/build.sh
bash staging/molssi_bse_gaussian_basis_exponents_coefficients_f64/verify.sh
```

`verify.sh` reimplements resolution, element-reference tracking, decoding and
selection independently, using sorted-merge containment (on exact and on
4-significant-digit rounded values) instead of Counter intersection, and fails
on any selection mismatch. It then
checks each sample byte for byte against the wheel, along with the sha256,
index fields, min/max, non-constancy, and the manifest totals. Logs are
written under `.data/logs/molssi_bse_gaussian_basis_exponents_coefficients_f64/`.
