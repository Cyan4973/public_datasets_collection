# SuiteSparse PARSEC real-space DFT Hamiltonian values (float64)

This recipe collects the stored nonzero values of all 21 matrices in the
SuiteSparse Matrix Collection's PARSEC group
(<https://sparse.tamu.edu/PARSEC?per_page=All>, ids 1348-1368; the default
page view lists only the first 20, so SiO, id 1368, is easy to miss).
The matrices were contributed in 2005 by Y. Zhou, Y. Saad,
M. L. Tiago and J. R. Chelikowsky (University of Minnesota). Each one is the
self-consistent Kohn-Sham Hamiltonian of a molecule or nanocluster, discretized
on a real-space grid by the PARSEC pseudopotential density-functional code.
The clusters include Si/Ge/GaAs hydrogen-passivated clusters, SiO and SiO2, Na
clusters, benzene, CO and H2O. The order n ranges from 769 to 268,096.

Each sample is one matrix: the third (value) column of its Matrix Market
`coordinate real symmetric` file, in file order, as little-endian IEEE-754
binary64. The file stores only the lower triangle, in column-major order. Each
column starts with its diagonal entry, which holds the stencil centre plus the
local, Hartree and XC potentials at a grid point. The rest of the column is
off-diagonal stencil coefficients and nonlocal pseudopotential terms.

## Material character

- Off-diagonal entries are dominated by a handful of exact high-order
  finite-difference Laplacian coefficients for the grid spacing of that
  matrix. Examples in SiH4 are -3.047619047619022, 0.4761904761904712 and
  -0.09406231628453866. In GaAsH6 the six stencil values cover about 56% of
  the entries, and the largest one is about 10%. Nonlocal pseudopotential
  terms add a long tail of distinct values (263,484 distinct values in
  GaAsH6).
- Diagonal entries form a smooth potential field, so almost all of them are
  distinct.
- The largest single value stays far below the 80% fill limit (10-16% in the
  probed matrices). Both build and verify enforce this limit.

One code, one discretization, one unit system and one generation process
apply across the group. Grid spacing differs per matrix, so the stencil
coefficient set does too.

## Scope and size

| quantity | value |
|---|---|
| tarballs downloaded | 21, 465,618,064 bytes |
| samples | 21 (one per matrix) |
| primary values | 58,487,914 |
| primary bytes | 467,903,312 |
| median sample | 2,626,974 values (Si34H36) |
| smallest / largest | Si2 9,285 values / Ga41As41H72 9,378,286 values |

The stored count per matrix equals the size-line count and (listed nnz + n)/2
from the group page. These counts are pinned in `scripts/parsec_mtx.py`.

## Run

```bash
bash staging/suitesparse_parsec_dft_hamiltonian_values_f64/download.sh
bash staging/suitesparse_parsec_dft_hamiltonian_values_f64/build.sh
bash staging/suitesparse_parsec_dft_hamiltonian_values_f64/verify.sh
```

`download.sh` fetches `https://sparse.tamu.edu/MM/PARSEC/<name>.tar.gz`. These
URLs 301-redirect to the collection's Cloudflare R2 bucket; the redirect is
followed and not hardcoded. Each file is fetched with resumable curl into a
`.part` file. The script then checks:

- the exact byte size;
- the R2 ETag: plain MD5, or for multipart uploads the MD5 of the 8 MiB part
  MD5s with a `-N` suffix;
- the Matrix Market banner and the size line.

It writes `SHA256SUMS.observed` and re-checks the CC-BY 4.0 sentence on the
about page.

`build.sh` streams each `.mtx` member through Python `tarfile` without
extracting it. It enforces the banner, pinned counts, strict lower-triangle
column-major ordering with diagonal-first columns, exactly n diagonal entries,
finite values, and a decimal round-trip for every token. `verify.sh` decodes
each member again through an independent `struct`-based path. It compares the
SHA-256 against each sample file and checks the index and manifest totals,
non-degeneracy (at least 1000 distinct values), fill and sign mix.

Logs go to `.data/logs/suitesparse_parsec_dft_hamiltonian_values_f64/`.

## Novelty

This is not a new source or a new modality. It is new content, real-space
DFT Hamiltonian operators, in the existing sparse-matrix-values modality:
the local family `nist_matrix_market_sparse_matrices` (vocabulary type
`sparse_matrix_entries`) already holds Matrix Market stored values, there
Harwell-Boeing bcsstk structural-stiffness FEM matrices. The measurement type
`dft_realspace_hamiltonian_matrix` records the different physical operator.
The value statistics also differ: FEM stiffness values are broadly
distributed, while these are a few exact finite-difference stencil
coefficients plus a long tail of potential and pseudopotential values.

Strict v2 result on the earlier 20-matrix build, before SiO (+1.2% of
values) was added (verdict OK, not redundant). The driver re-measures the
21-matrix output:

| neighbour | fdist | d_bf | c_top3 |
|---|---|---|---|
| `nyu_abc_cad_step_cartesian_point_xyz_f64` (nearest) | 0.19 | not computed | not computed |
| `pglib_opf_matpower_cases_numeric:gen_matrix_f64` | 0.30 | 0.10 | 0.23 |
| `nist_matrix_market_sparse_matrices` / `tr_train:nist_matrix_market_sparse_f64` | 0.36 | 0.49 | 0.51 |

The candidate's own best bruteforce ratio is 5.19 (top op `zl.range_pack`), and
the production-model gap is -5.0%. The largest single value fills at most
16.5% of any matrix; the six stencil coefficients together fill 31-94%.

The advisory interleave screen flags lag 2 (ratio 0.0028). This is a false
positive. The screen compares raw 64-bit patterns (array code `Q`), not float
values. The 12th-order finite-difference stencil coefficients alternate in
sign (in SiH4: -3.0476, +0.4762, -0.0941, +0.0159, -0.0018, +0.0001). Each
lag-1 step therefore crosses the sign bit, a huge integer jump, while lag-2
steps do not. On the float values, over the first 200k values of each matrix,
the median |x[i+2]-x[i]| / |x[i+1]-x[i]| ratio is 0.83 to 5.2, never below
0.83. The real period is lag 6, the stencil repeat within one value column:
the lag-6 median difference is 0 in the large matrices. There is no
interleaved tuple. Each value column is one scalar quantity.

## License and attribution

The SuiteSparse about page (<https://sparse.tamu.edu/about>) says: "This
website software (except for ssget) is under the MIT License. The matrices
themselves are under the CC-BY 4.0 License."

Please cite:

- T. A. Davis and Y. Hu, *The University of Florida Sparse Matrix Collection*,
  ACM TOMS 38(1), 2011, doi:10.1145/2049662.2049663;
- Kolodziej et al., *The SuiteSparse Matrix Collection Website Interface*,
  JOSS 4(35):1244, 2019;
- the PARSEC contributors Zhou, Saad, Tiago and Chelikowsky, and
  Chelikowsky, Troullier and Saad, PRL 72:1240 (1994).

Modification statement required by CC BY: only the value column of each
matrix is kept, re-encoded as exact little-endian binary64. Indices and
header metadata are dropped, and the values are otherwise unchanged.
