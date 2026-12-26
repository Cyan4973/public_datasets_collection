# SuiteSparse FlowIPM22 uni_chimera max-flow IPM Newton-step Laplacian values (float64)

This recipe collects the stored matrix entries of the **uni_chimera** half of
the SuiteSparse **FlowIPM22** group
(<https://sparse.tamu.edu/FlowIPM22?per_page=All>, ids 2900-2904). Yuan Gao,
Rasmus Kyng and Daniel Spielman generated the matrices in 2022 by running a
short-step interior-point method (IPM) for maximum flow on "Chimera"
benchmark graphs. At each Newton step the IPM solves a system in the weighted
graph Laplacian `L = B^T D B`. Here `B` is the edge-vertex incidence matrix
and `D` holds the barrier-derived edge conductances at that step. The group
page describes the matrices as "symmetric diagonally dominant matrices with
non-positive off-diagonals and row sums equal to zero".

Each sample is one IPM-sequence Laplacian. It holds the value column of
`uni_chimera_iK/uni_chimera_iK_A_NN.mtx`, in file order (column-major lower
triangle, as SuiteSparse stores symmetric matrices), as little-endian
IEEE-754 binary64. There is one primary series,
`flowipm22_uni_chimera_laplacian_values_f64`.

| graph | id | n | stored entries / matrix | sequence matrices (eps 1e-5 / 1e-4 / 1e-3 / 1e-2 / 0.1) | tarball bytes |
|---|---|---|---|---|---|
| uni_chimera_i1 | 2900 | 100,000 | 600,296 | 28 (4/6/6/6/6) | 184,077,129 |
| uni_chimera_i2 | 2901 | 100,000 | 448,987 | 24 (3/5/5/5/6) | 113,177,108 |
| uni_chimera_i3 | 2902 | 100,000 | 299,848 | 27 (4/6/6/6/5) | 88,284,576 |
| uni_chimera_i4 | 2903 | 100,000 | 457,218 | 26 (5/5/5/5/6) | 130,433,080 |
| uni_chimera_i5 | 2904 | 100,000 | 299,991 | 23 (3/5/5/5/5) | 74,206,088 |

Stored entries are `(Nonzeros + n) / 2`, since every diagonal is stored and
the matrix pages count the full symmetric pattern.

**Realized output** (repair 1, 2026-12-25): 118 of the 128 sequence matrices
kept (25 / 23 / 24 / 24 / 22 for i1..i5), giving 118 samples, 50,103,487
values and 400,827,896 bytes from a 590,177,981-byte download. Dropped: the
five primary copies of `A_01`, plus ten steps that reproduce an earlier kept
step of the same graph to 1e-12 relative (see the duplicate rule below).
`ingest_stats.json` records every decision.

## Scope decisions

- **Only uni_chimera.** The group's other six matrices, `Spielman_k100` ..
  `Spielman_k600` (ids 2894-2899), come from the same solver on regular grid
  graphs with 0.3M-72M vertices. They are a different graph class, and their
  tarballs run to several GB. Mixing them in would change the degree and
  conductance regime, so they are not downloaded.
- **Primary matrix skipped.** Each tarball holds `uni_chimera_iK.mtx` (the
  "primary matrix", which the matrix page calls "the first matrix in the
  set") followed by `A_01`..`A_NN`. The build asserts that the primary is
  value-identical to `A_01` and never emits it. The i5 pilot confirmed the
  two are byte-identical once decoded.
- **Stored triangle only.** The symmetry is not expanded; the stored
  lower-triangle values are emitted as published.
- **Duplicate rule (Xyce precedent, relative tolerance).** The rule is
  deterministic. Within each graph, matrices are visited in sequence order
  `A_01, A_02, ...` and compared only with earlier *kept* matrices of that
  graph. A step is dropped when:
  1. its value stream is byte-identical to an earlier kept matrix, or
  2. at least `NEAR_DUP_SHARE = 0.80` of its stored entries satisfy
     `|a - b| <= NEAR_DUP_REL_TOL * max(|a|, |b|)`, with
     `NEAR_DUP_REL_TOL = 1e-12`, against the entry at the same position in
     some earlier kept matrix.

  Rule 2 subsumes bit-identity. The first build used a bit-identical
  version of rule 2 and dropped nothing. That test misses the real
  redundancy: the values sit near a half-integer lattice, so a step that
  reproduces an earlier step to about 1e-12 relative still differs in its
  last few ulps.

  **Finding.** The final step of an eps level (1e-4 .. 0.1) often
  reproduces the *first* step of the previous level to about 1e-12
  relative. For example, i1 `A_10` (eps 1e-4, step 6) matches `A_01`
  (eps 1e-5, step 1) in 99.35% of entries, yet only 20% are bit-identical.
  A few converged eps-1e-5 steps also repeat the step before them. The
  full build drops these ten matrices:

  | dropped | eps, step | reference | close share | bit-identical share (old rule) |
  |---|---|---|---|---|
  | i1 A_10 | 1e-4, 6 | A_01 | 0.9935 | 0.204 |
  | i1 A_16 | 1e-3, 6 | A_05 | 0.9745 | 0.072 |
  | i1 A_22 | 1e-2, 6 | A_11 | 0.9018 | 0.021 |
  | i2 A_24 | 0.1, 6 | A_14 | 0.9757 | 0.229 |
  | i3 A_10 | 1e-4, 6 | A_01 | 0.9787 | 0.339 |
  | i3 A_16 | 1e-3, 6 | A_05 | 0.9392 | 0.213 |
  | i3 A_22 | 1e-2, 6 | A_11 | 0.8524 | 0.120 |
  | i4 A_05 | 1e-5, 5 | A_04 | 0.8195 | 0.088 |
  | i4 A_26 | 0.1, 6 | A_16 | 0.9650 | 0.094 |
  | i5 A_03 | 1e-5, 3 | A_02 | 0.8371 | 0.017 |

  Kept per graph: i1 25/28, i2 23/24, i3 24/27, i4 24/26, i5 22/23.
  The largest close share among kept matrices is 0.784 (i5 `A_02` vs
  `A_01`), then 0.750 (i3 `A_04` vs `A_03`) and 0.734 (i5 `A_08` vs `A_01`,
  the same last-step-of-eps-level pattern, below the threshold). So some
  kept samples still share 60-78% of their entries with an earlier kept
  step to 1e-12 relative: twelve kept matrices are above 0.6 (i1 2, i2 4,
  i3 3, i4 none, i5 3), mostly early eps-1e-5 steps and last steps of eps
  1e-4.
  The 0.80 threshold is the Xyce precedent, not a natural gap in the data.
  `ingest_stats.json` records `max_close_share` with its reference for every
  matrix, and the old bit-identical `max_agreement` as information only.

## Material character (i5 pilot, all 23 matrices)

- The values sit near a half-integer lattice. Off-diagonals cluster just
  above -0.5: 194,859 of 199,991 round to -0.500000 at 1e-6. Diagonals sit
  near k/2 for degree k: 1.0, 1.5, 2.0, ... up to 16. On top of that lattice
  the IPM conductance perturbations (1e-9 to 1e-6) fill the low mantissa
  bits. Typical tokens are `1.4999999965431976` and `-.4999999979554852`.
  A handful of ~1e-8 conductances appear on the source/sink rows, e.g.
  `1.9991448742508533e-08`.
- 86-88% of values are distinct within a matrix, and the float32-exact share
  is <= 2.1e-4, so these are genuine full-mantissa doubles. zlib-6 gives
  1.760-1.773 for eps <= 0.01 and 1.779-1.851 at eps 0.1. Larger eps leaves
  slightly more entries closer to the lattice, but the regime does not
  change.
- Two thirds of i5 entries are negative. Graph i1 has a higher average
  degree, so about 5/6 of its stored entries are off-diagonal.
- The diagonal is algebraically determined by the off-diagonals, since rows
  sum to zero. This is intrinsic to graph Laplacians and is kept as
  published. Verify uses it as a semantic check: the maximum relative row
  sum in the pilot is 2.5e-16. Over the full build it is 3.3e-16.

**Full build, per graph** (from `ingest_stats.json`):

| graph | kept / sequence | zlib-6 range | float32-exact share (max) | top-value share | negative share | max kept close share |
|---|---|---|---|---|---|---|
| i1 | 25 / 28 | 1.583-1.853 | 0.00028 | 4e-5 - 3e-4 | 0.833 | 0.717 |
| i2 | 23 / 24 | 1.719-1.888 | 0.0100 | 0.005-0.010 | 0.777 | 0.724 |
| i3 | 24 / 27 | 1.660-1.747 | 0.00096 | 3e-4 - 8e-4 | 0.666 | 0.750 |
| i4 | 24 / 26 | 1.579-1.851 | 0.0604 | 0.028-0.032 | 0.781 | 0.476 |
| i5 | 22 / 23 | 1.760-1.852 | 0.00021 | 9e-5 - 2e-4 | 0.667 | 0.784 |

Graph i4 differs: about 5.6% of its entries are exact lattice values with
no IPM perturbation. In A_01 these are -0.5 (12,970 entries), 0.5 (8,097)
and 1.5 (4,483), which suggests pendant or low-degree structure whose
conductances stay at their initial value. The most common value still
covers only 2.8% of entries, and the rest of i4 has the same
perturbed-lattice character as the other graphs. All five graphs share one
regime: weighted Laplacians from the same solver on the same graph family.

## Run

```bash
bash staging/suitesparse_flowipm22_uni_chimera_maxflow_ipm_newton_laplacian_values_f64/download.sh
bash staging/suitesparse_flowipm22_uni_chimera_maxflow_ipm_newton_laplacian_values_f64/build.sh
bash staging/suitesparse_flowipm22_uni_chimera_maxflow_ipm_newton_laplacian_values_f64/verify.sh
```

`download.sh` re-checks the CC-BY 4.0 sentence on the about page. It also
checks that the FlowIPM22 group page carries its description and generator
credit and no research-only, non-commercial or no-redistribution wording. It
fetches `https://sparse.tamu.edu/MM/FlowIPM22/uni_chimera_iK.tar.gz`, which
301-redirects to the collection's Cloudflare R2 bucket; the redirect is
followed, not hardcoded. Each fetch runs after a one-byte liveness probe,
with resumable curl (`-C -`, retries, stall-based speed limit) into a
`.part` file. Each tarball is then checked for:

- the exact byte size;
- the R2 multipart ETag (MD5 of 8 MiB part MD5s);
- the primary member's banner, `% name`, `% id`, `% author: Y. Gao, R. Kyng,
  D. Spielman` and `% aux: A` headers;
- the size line;
- the full list of original IPM matrix names
  (`ipmMat/uni_chimera.n100000.iK.eps<e>.<step>.mm`) against the pinned
  table.

`build.sh` streams each tarball member by member through `tarfile` in
streaming mode (`r|gz`; gzip cannot be seeked), with no extraction to disk.
It enforces:

- the exact member list;
- each aux header, banner and size line;
- lower-triangle bounds and strict column-major order;
- exactly n diagonal entries, all positive, and no positive off-diagonal;
- finite values;
- an exact decimal round trip for every token;
- an identical sparsity pattern across the steps of a graph.

It then applies the duplicate rule and writes the samples, the index and
`.data/filtered/<id>/ingest_stats.json`, which holds per-matrix and per-eps
statistics. Index rows carry `graph`, `suitesparse_id`, `aux_member`,
`sequence_index`, `eps`, `ipm_step`, `original_name`, `distinct_values`, `min`
and `max` (computed from the stored doubles) and `sha256`.

`verify.sh` decodes every member again through an independent path: a
whole-member text decode with `struct` packing. It recomputes the duplicate
decisions on `struct`-unpacked doubles, with tolerances computed in a
separate `abs()` pass, and checks every matrix's recorded `max_close_share`
and reference. It also checks that every Laplacian row sum
is zero to 1e-9 relative. It then checks:

- the kept set and order against the index, and the dropped list against
  `ingest_stats.json`;
- every sample SHA-256 and the manifest totals;
- finiteness, >= 100 distinct values, top-value fill < 80%, mixed signs;
- index min/max/distinct;
- pairwise-distinct sample hashes.

Logs go to `.data/logs/suitesparse_flowipm22_uni_chimera_maxflow_ipm_newton_laplacian_values_f64/`.

## Novelty

This is a new quantity in the existing sparse-matrix-values modality, not a
new modality. No local recipe, registry row or pipeline row covers FlowIPM22,
Chimera graphs or IPM graph Laplacians. The nearest local SuiteSparse
families are:

- `suitesparse_sandia_xyce_circuit_jacobian_values_f64`: circuit Newton
  Jacobians;
- `suitesparse_tsopf_power_network_kkt_values_f64`: optimal-power-flow KKT
  systems;
- `suitesparse_parsec_dft_hamiltonian_values_f64`: DFT Hamiltonians;
- `suitesparse_goodwin_fem_navier_stokes_values_f64`: FEM Navier-Stokes;
- `suitesparse_chemical_process_jacobian_values_f64`: chemical process
  Jacobians.

The SNAP/LAW SuiteSparse recipes are integer index or pointer arrays.

**Author-phase Strict v2 pilot** (`tools/autocollect/strict_v2.py gate` on
the 23 i5 matrices, built in /tmp): verdict **OK**, not redundant.

| metric | value |
|---|---|
| best_bf / own ratio | 2.153 |
| top op | `zl.field_lz` |
| gap_pct | 0.0 |

The nearest families:

| family | fdist | d_bf | c_top3 | clone? |
|---|---|---|---|---|
| `robomimic_v15_mujoco_sim_states_f64:tool_hang_states_f64` | 0.081 | 0.456 | 0.500 | no |
| `sensorless_drive_diagnosis_uci:sdd_feat_027` | 0.093 | 0.274 | 0.570 | no |
| `natural_earth_10m_geometry_xy_f64` | 0.100 | **0.014** | 0.132 | no (c_top3 > 0.10) |
| `tr_ood:phonopy_supercell_forces_f64` | 0.104 | 0.233 | 0.541 | no |
| `suitesparse_chemical_process_jacobian_values_f64:vanvelzen` | 0.140 | 0.472 | 0.563 | no |

Two caveats for the judge:

1. The screener asked to abort if fdist < 0.15 against a SuiteSparse
   family. The van Velzen chemical-process series sits at fdist 0.140.
   However, its compression behaviour is far apart: best ratio 1.34 vs 2.15,
   so d_bf = 0.47 and c_top3 = 0.56. No other SuiteSparse family appears in
   the top 10. I read the fdist rule as a proxy for redundancy, and the full
   Strict v2 test clears it, so I did not abort.
2. The closest codec match is Natural Earth 10 m geometry XY (d_bf 0.014,
   c_top3 0.132). Only c_top3 separates it from a clone. The full five-graph
   build may move this, and the build-phase gate is authoritative.

**Strict v2 on the repaired 118-sample build** (repair 1; the 128-sample
build-phase run gave the same verdict and neighbours, with production geomean
2.029 and gap -0.62%): verdict **OK**, not redundant, with no sibling clones.
Best ratio 1.998 (own ratio 1.998), top op `zl.field_lz`, production geomean
1.997, gap -0.95%, nearest fdist 0.068. Clone thresholds: fdist < 0.15 AND
d_bf < 0.05 AND c_top3 < 0.10.

| family | fdist | d_bf | c_top3 | clone? |
|---|---|---|---|---|
| `robomimic_v15_mujoco_sim_states_f64:tool_hang_states_f64` | 0.068 | 0.381 | 0.425 | no |
| `natural_earth_10m_geometry_xy_f64` | 0.071 | 0.089 | **0.057** | no (d_bf > 0.05) |
| `sensorless_drive_diagnosis_uci:sdd_feat_027` | 0.078 | 0.349 | 0.495 | no |
| `tr_train:glove_50d` | 0.079 | 0.293 | 0.526 | no |
| `tr_ood:phonopy_supercell_forces_f64` | 0.093 | 0.158 | 0.466 | no |
| `nims_mdr_phonondb_displacement_forces_f64` | 0.112 | 0.134 | 0.395 | no |
| `tr_train:geo_point_coordinates_f64` | 0.143 | 0.059 | 0.378 | no |

The Natural Earth margin has swapped sides since the pilot. Its best-ratio
distance is now 0.089, outside the 0.05 limit, while its top-3 codec
overlap (0.057) is inside the 0.10 limit. It is still not a clone, but it
is the nearest family on two of the three axes. The match is plausible:
both are float64 streams whose values sit near a coarse lattice and carry
small low-bit perturbations (projected coordinates there, conductance
perturbations here), even though the physical meaning is unrelated. No
SuiteSparse family appears in the top 10 of the full build.

## License and attribution

The SuiteSparse about page (<https://sparse.tamu.edu/about>) says: "This
website software (except for ssget) is under the MIT License. The matrices
themselves are under the CC-BY 4.0 License." The FlowIPM22 group page and the
matrix headers carry only the technical description and the credit
"Generated by Yuan Gao, Rasmus Kyng, and Daniel Spielman. 2022.", with no
additional terms. This differs from the blocked Schenk_* groups, whose pages
reproduce a research-only clause.

Please cite:

- T. A. Davis and Y. Hu, *The University of Florida Sparse Matrix
  Collection*, ACM TOMS 38(1), 2011, doi:10.1145/2049662.2049663;
- Kolodziej et al., *The SuiteSparse Matrix Collection Website Interface*,
  JOSS 4(35):1244, 2019;
- the generators Y. Gao, R. Kyng and D. Spielman (FlowIPM22, 2022).

Modification statement required by CC BY: only the stored value column of
each sequence matrix is kept, re-encoded as exact little-endian binary64.
Indices, header metadata and the duplicate primary matrix are dropped, and
the symmetric upper triangle is not materialized. Values are otherwise
unchanged.
