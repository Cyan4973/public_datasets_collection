# SuiteSparse TSOPF power-network OPF matrix values (float64)

This recipe collects the stored nonzero values of the SuiteSparse Matrix
Collection's TSOPF group (<https://sparse.tamu.edu/TSOPF?per_page=All>, ids
2219-2245, 27 matrices). Guangchao Geng (Institute of Power System, Zhejiang
University) contributed them in 2009. They are the linear systems that the
interior-point Newton steps of transient-stability-constrained optimal power
flow (TSOPF) produce, on 9- to 2383-bus networks with 1 to 30 fault
contingencies. The recipe keeps exactly one matrix per base network (7 of
the 27): the Full-Space matrix where one exists, otherwise the Reduced-Space
matrix, in each case the largest contingency rung. The contributor describes
two formulations:

- **Full-Space (FS)**: left-hand side `A`, symmetric indefinite. The Matrix
  Market file is `coordinate real symmetric` and stores the lower triangle
  only.
- **Reduced-Space (RS)**: left-hand side `Ck`, unsymmetric indefinite. The
  file is `coordinate real general` and stores every entry.

Each sample is one matrix: the value column of `<name>/<name>.mtx`, in file
(column-major) order, as little-endian IEEE-754 binary64. The two
formulations have different storage and structure, so they go into two
separate primary series and are never mixed:

| series | matrices | values | bytes | smallest / largest sample |
|---|---|---|---|---|
| `tsopf_fs_values_f64` | 4 (b9_c6, b39_c30, b162_c4, b300_c3) | 9,434,515 | 75,476,120 | FS_b9_c6 75,801 / FS_b300_c3 6,578,753 |
| `tsopf_rs_values_f64` | 3 (b678_c2, b2052_c1, b2383_c1; networks with no FS matrix) | 31,714,218 | 253,713,744 | RS_b2052_c1 6,761,100 / RS_b2383_c1 16,171,169 |

Total: 7 samples, 41,148,733 values, 329,189,864 bytes. The download is
297,765,028 bytes across 7 tarballs, plus the about page.

Per-sample stats from the build log: top-value fill is 9.5% at most
(FS_b9_c6) and under 4% elsewhere. Distinct values range from 656
(FS_b9_c6) to 762,837 (RS_b2383_c1). The float32-exact fraction is
0.4-19.4% (RS_b2383_c1 0.4%, FS_b9_c6 19.4%).

## Material character

Author-phase probe results on the complete small files (FS_b9_c1 and
RS_b9_c6, neither of which is collected any more) and on the first 256 KiB of
every tarball:

- The values have low cardinality and repeat heavily, at full double
  precision. FS_b9_c1 has 12,831 values but only 290 distinct ones. RS_b9_c6
  (an author-phase probe of a file no longer collected) has 54,082 values and
  326 distinct ones. The collected FS_b9_c6 has 75,801 values and 656
  distinct ones. The most frequent values are
  `1.0`, `-1.0` and `-1.8849555921538759` (= -0.6*pi, a time-step constant
  of the discretized swing equation), each repeated once per time step and
  contingency. Their individual shares were 9.4% (FS_b9_c1) and 13.3%
  (RS_b9_c6) in the probe, and are at most 9.5% (FS_b9_c6) in the collected
  output, far below the 80% fill limit that both build and verify enforce.
- In the small probed files only 19-27% of the values are float32-exact
  (0.4-19.4% across the collected samples). Most tokens carry 16-17
  significant digits (e.g. `-9.245562130177514e-7`, `.9615384615384615`).
- Values are mixed-sign per-unit coefficients from about 1e-7 to a few
  thousand (e.g. the FS barrier/penalty diagonal `-2600`, `-2212.5`).

## Exclusions and near-duplicates (please read)

- **TSOPF_RS_b2383 (id 2219) is excluded.** It has the same n (38,120),
  nnz (16,171,169) and pattern as TSOPF_RS_b2383_c1 (id 2236). The decoded
  prefix probed (23,179 entries) is byte-identical, and the decompressed
  .mtx sizes differ by only 34,717 of 540 MB. Keeping both would double-count
  a 133 MB matrix.
- **TSOPF_FS_b300 (id 2220) is excluded.** It has the same pattern as
  TSOPF_FS_b300_c1. Within the probed prefix the indices are identical, and
  40,147 of 42,816 values are identical. The differences are diagonal
  penalty entries (`-2.4` vs `-2600`, ...). The group note says matrix titles
  were corrected in 2009; these two look like the same system saved twice
  with different barrier parameters.
- **Only the largest contingency rung per formulation and base system is
  kept.** Within one base system and formulation (e.g. RS_b300_c1/c2/c3),
  the matrix for k contingencies contains the base-case blocks and the
  earlier contingencies' blocks of the smaller rungs, shifted in index, plus
  new blocks for the added contingencies. The acceptance review measured that
  99.2-99.9% of a smaller rung's 16-value blocks occur verbatim in the
  largest rung of the same system, and that adding the smaller rungs gains
  only 0.5-2.3% (RS) or 5-12% (FS) of zstd --long compressed content. They are
  within-series near-duplicates and would leak across file-level splits, so
  these 14 are not downloaded: FS_b9_c1, FS_b39_c7, FS_b39_c19, FS_b162_c1,
  FS_b162_c3, FS_b300_c1, FS_b300_c2, RS_b39_c7, RS_b39_c19, RS_b162_c1,
  RS_b162_c3, RS_b300_c1, RS_b300_c2 and RS_b678_c1 (ids 2221, 2222, 2224,
  2225, 2227, 2229, 2230, 2232, 2233, 2237, 2238, 2240, 2242, 2243).
- **The RS matrix of a network that also has an FS matrix is excluded.**
  For the four networks that exist in both formulations (b9, b39, b162,
  b300), the acceptance review of the earlier 11-sample build measured the
  RS matrix as a near-copy of the FS matrix: the share of RS 8-value blocks
  found verbatim in the FS matrix is 46.6% (b9), 83.2% (b39), 89.8% (b162)
  and 96.1% (b300). With zstd -19 --long=31, appending the RS matrix to its
  FS counterpart adds only 11% / 4% / 3% / 1.7% of the RS file's own
  compressed size. The reverse is not true: FS beyond RS still adds 31-48%,
  so FS is the superset and is kept. RS_b9_c6, RS_b39_c30, RS_b162_c4 and
  RS_b300_c3 (ids 2245, 2241, 2234, 2239) are therefore not downloaded.
  Matrices of different networks each add 99-100% new content.
- **Exactly one matrix per base network.** Build and verify fail if two
  matrices with the same base-network key (`b<digits>`, across both
  formulations) are ever pinned. The result is 7 distinct networks: 4 in FS
  (9, 39, 162, 300 buses) and 3 in RS (678, 2052, 2383 buses), which have no
  FS matrix in the source.
- Build fails if any two samples have identical decoded value streams.
- RHS members (`<name>_b.mtx`, present in some tarballs) are not emitted.
  Neither are row/column indices.
- The `%` title comments inside the .mtx files swap the "Full-Space" and
  "Reduced-Space" labels: in the author-phase probe, FS_b9_c1 was titled
  "Reduced-Space". This recipe
  follows the matrix names, the banners and the contributor's group
  description (FS = symmetric A, RS = unsymmetric Ck). Both agree with the
  storage type.

## Run

```bash
bash staging/suitesparse_tsopf_power_network_kkt_values_f64/download.sh
bash staging/suitesparse_tsopf_power_network_kkt_values_f64/build.sh
bash staging/suitesparse_tsopf_power_network_kkt_values_f64/verify.sh
```

`download.sh` fetches `https://sparse.tamu.edu/MM/TSOPF/<name>.tar.gz`. These
URLs 301-redirect to the collection's Cloudflare R2 bucket; the redirect is
followed, not hardcoded. Each file is fetched with resumable curl
(`-C -`, stall-based speed limit) into a `.part` file. The script then
checks:

- the exact byte size;
- the R2 ETag;
- the banner;
- the `% name: TSOPF/<name>` header;
- the size line.

It writes `SHA256SUMS.observed` over the 7 pinned tarballs and re-checks
the CC-BY 4.0 sentence on the about page. Earlier runs of this script
downloaded the now-dropped smaller rungs and FS-covered RS matrices, so it
deletes any unpinned
`TSOPF_*.tar.gz` (or `.part`) left in its own download directory.

`build.sh` streams each A/Ck member through Python `tarfile`, with no
extraction to disk. It enforces:

- at most one pinned matrix per base network, across both formulations;
- the formulation banner;
- the pinned n and stored count;
- index bounds;
- strict column-major order, with lower-triangle storage for FS;
- implied full nnz (FS: 2*stored - diagonal; RS: stored) equal to the
  group-page nnz;
- finite values;
- an exact decimal round trip for every token.

`verify.sh` decodes each member again through an independent text-mode
`struct` path. It compares the SHA-256 against each sample file and checks:

- the index and the per-series manifest totals;
- at least 100 distinct values per sample (the smallest, FS_b9_c6, has 656);
- fill below 80%;
- mixed signs;
- pairwise-distinct sample hashes;
- at most one matrix per base network, across both formulations.

Logs go to `.data/logs/suitesparse_tsopf_power_network_kkt_values_f64/`.

## Novelty

This is a new quantity in the existing sparse-matrix-values modality, not a
new modality:

- `nist_matrix_market_sparse_matrices` holds Harwell-Boeing structural FEM
  stiffness matrices.
- `suitesparse_parsec_dft_hamiltonian_values_f64` holds real-space DFT
  Hamiltonians from the same archive.
- `pglib_opf_matpower_cases_numeric` holds power-system case tables (bus,
  branch and generator parameters), not solver matrices.

TSOPF is power-system optimization KKT/Newton systems, with
low-cardinality, repeat-heavy, full-mantissa values. The driver's Strict v2
measurement, taken on the earlier 11-sample build (before the four
FS-covered RS matrices were dropped), returned STRONG, with no redundant
series and no sibling clones: FS nearest-family feature distance 0.52 and
compression gap -11.37%; RS nearest distance 0.36 and gap -3.48%. Those
figures have not been re-measured on the current 7-sample build; the RS
series now holds only the three large networks that have no FS matrix.

## License and attribution

The SuiteSparse about page (<https://sparse.tamu.edu/about>) says: "This
website software (except for ssget) is under the MIT License. The matrices
themselves are under the CC-BY 4.0 License." The TSOPF group description
contains only the contributor's technical notes and no extra terms.

Please cite:

- T. A. Davis and Y. Hu, *The University of Florida Sparse Matrix
  Collection*, ACM TOMS 38(1), 2011, doi:10.1145/2049662.2049663;
- Kolodziej et al., *The SuiteSparse Matrix Collection Website Interface*,
  JOSS 4(35):1244, 2019;
- the TSOPF contributor Guangchao Geng (Zhejiang University, 2009).

Modification statement required by CC BY: only the value column of each A/Ck
matrix is kept, re-encoded as exact little-endian binary64. Indices, header
metadata and RHS members are dropped, and the values are otherwise
unchanged.
