# IAEA RIPL-4: BSkG3 + combinatorial spin- and parity-dependent level densities (float64)

A nuclear level density gives the number of excited states per MeV, as a function of excitation
energy U, spin J and parity pi. Statistical-model (Hauser-Feshbach) reaction codes such as TALYS
take it as an input. RIPL-4, the IAEA Reference Input Parameter Library, distributes several
microscopic level-density models. This recipe collects one of them: the **BSkG3 Skyrme-HFB plus
combinatorial** tables (S. Goriely et al. 2025, provided to RIPL on 19 Aug 2025). They cover
about 7,677 nuclei with 8 <= Z <= 110 and are computed at the BSkG3 ground-state deformation.

These values are **computed model output, not measurements**. They are a genuine physical
quantity (MeV^-1), and the tables are the published machine-facing artifact that reaction codes
read.

- Source: <https://github.com/IAEA-NDS/RIPL-4>, pinned at commit `ef97ec77008f2728da708221abfacf4ad01ef08a`
  (main, 2026-12-18). The files come from raw.githubusercontent.com, because `nds.iaea.org/RIPL-4`
  answers 403 to scripted clients.
- Files: `densities/total/bskg3-comb/z008.tab` … `z110.tab` (103 files, 468,857,412 bytes in
  total), plus `bskg3-comb-tab.readme` and `LICENSE.md`.
- License: `LICENSE.md` says "Unless otherwise indicated, numerical data developed and distributed
  as part of RIPL-4 are made available under the Creative Commons Attribution 4.0 International
  (CC BY 4.0) licence" and "RIPL-4 numerical data --> CC BY 4.0". Cite RIPL-4, Goriely et al. 2025
  and Grams et al. 2023 (BSkG3).

## Output

The recipe writes one sample per isotopic-chain file:
`samples/<id>/bskg3_comb_rho_u_j_pi_f64/zXXX.bin`, little-endian IEEE-754 float64 in C order
`[nucleus][parity][energy][spin]`:

- nucleus: every nucleus in the file, in file order, which is ascending A (22 to 108 nuclei per file);
- parity: positive, then negative (the source block order);
- energy: the 60 source rows U = 0.25, 0.5, … 5 (step 0.25), 5.5 … 10 (step 0.5), 11 … 20 (step 1),
  22.5, 25, 30, 40 … 200 MeV (step 10);
- spin: the 50 spin columns, J = 0..49 for even A and J = 1/2..99/2 for odd A. The source labels
  them `J=00..J=49` or `J=01/2..J=99/2` depending on A, and the recipe checks that the label set
  matches the parity of A.

Each nucleus contributes 2 × 60 × 50 = 6,000 values.

| quantity | value (expected, checked by build and verify) |
| --- | --- |
| samples | 103 (Z = 8..110, every file) |
| nuclei | 7,677 |
| values / bytes | 46,062,000 / 368,496,000 |
| median sample | about 498,000 values (83 nuclei) |

Index rows carry `z`, `source_file`, `source_commit`, `source_sha256`, `n_nuclei`,
`mass_numbers`, `sample_shape`, `zero_count`, `above_f32_max_count`, and `min` / `max` /
`min_nonzero` (computed from the stored float64), plus the sample `sha256`.

### Value statistics (realized over all 103 samples, 46,062,000 values)

- **Exact zeros:** 14,148,196 values, 30.7% overall; per sample from 15.9% (z109) to 66.2% (z008).
  The light chains (Z = 8..16) have the most zeros, around 63-66%. A zero
  means the model has no states at that (U, J, pi), typically high spin at low energy. These are
  genuine table values and are kept. verify.sh fails on an all-zero or constant sample, on a sample
  with at least 90% zeros, and on an overall zero share of 50% or more.
- **Precision:** the source prints every value as a decimal `1p e9.2` field, so values carry
  3 significant digits. The conversion is `float()`, which rounds correctly to the nearest binary64.
- **Range and the float64 width:** the smallest non-zero value is 2.48e-5 and the largest is
  6.94e68 (z110). 4,202,938 values (9.1% overall) lie above the float32 maximum (3.4e38). That is
  0% in the nine lightest chains and up to 17.4% in z110, so float32 cannot hold these values
  without overflowing. verify.sh fails if fewer than 1% of all values exceed the float32 maximum.
  Every exponent stays at or below +68, and a 3-digit exponent (which Fortran would print
  without `E`, as in `1.00+100`) would abort the parse.

## Not collected

- the `U` and `T` columns, and the auxiliary `NCUMUL` (cumulative level count), `RHOOBS`
  (total level density) and `RHOTOT` (total state density) columns. All of them are parsed and
  validated, but none is emitted.
- the `zXXX.ld` normalisation-parameter files in the same directory.
- the other RIPL-4 level-density models (`thfb-comb`, `bsk14-comb`, `qrpabe`, `egsm`). They are
  different models and would form separate families.

## Scripts

- `download.sh` fetches the 105 pinned files with `curl -fL -C -` and stall-based limits
  (`--speed-limit 1024 --speed-time 120`, no `--max-time`). It checks each file's size and git
  blob SHA-1 (from the commit tree) and its SHA-256, all pinned in `scripts/files.tsv`
  (SHA-256 for 100 tables was recorded from the first download, after the git blob SHA-1
  check had passed). It writes every SHA-256 to
  `logs/<id>/sha256sums.latest.txt`. It then runs `scripts/check_download.py`, which requires
  ASCII files, own-Z banners, paired parity banners, 7,677 nuclei and the CC BY 4.0 text in
  `LICENSE.md`.
- `build.sh` first runs `scripts/selftest.py`. The self-test builds a synthetic 3-nucleus
  file, requires both parsers to reproduce it exactly, and requires both to reject 23
  mutations: `*********`, `1.00+100`, `NaN`, negative or unnormalised fields, overflow in an
  auxiliary column, wrong line length, wrong U, wrong Z, wrong parity order, mismatched A,
  decreasing A, wrong header, a missing row, a truncated file, stray text, non-ASCII bytes and a
  missing star line. `build.sh` then runs `scripts/build.py`, whose strict regex-based
  fixed-width parser lives in `scripts/ripl_common.py`.
- `verify.sh` re-parses every file with an independent, regex-free token parser in
  `scripts/verify.py`. That parser rebuilds each data line from its tokens to prove the
  fixed-width layout. `verify.sh` then byte-compares every sample, re-checks the index fields
  and the degeneracy rules, and compares the totals with the manifest.

## Caveats

- This is computed model output with 3-digit precision. It is smooth along energy and has a
  bell-shaped spin profile, so it may compress better than measured float64 data.
- The natural record is the published isotopic-chain file. Each file holds about 75 nucleus blocks
  of 6,000 values; the source distributes them per Z, and they are kept in that grouping.
- RIPL-4 is a living repository. The commit pin plus per-file git blob hashes make the build
  reproducible, but a later commit may revise the tables.
