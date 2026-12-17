# SuiteSparse PARSEC real-space DFT Hamiltonian values float64 development

## Outcome

Accepted `suitesparse_parsec_dft_hamiltonian_values_f64` on repair cycle 1 of 2. The first review was asked to add the 21st PARSEC matrix (SiO, id 1368), which the default group page view hides, and to correct every count. Both are done.

The family holds the stored nonzero values of every real-space Kohn-Sham Hamiltonian in the SuiteSparse PARSEC group. These are the self-consistent Hamiltonians, discretized on a real-space grid by the University of Minnesota PARSEC pseudopotential DFT code. They cover Si/Ge/GaAs hydrogen-passivated nanoclusters, SiO and SiO2, Na clusters, benzene, CO and H2O.

This is new content in an existing modality. The local `nist_matrix_market_sparse_matrices` recipe already holds Matrix Market stored values, there from bcsstk FEM stiffness matrices. Here the operator is a finite-difference Laplacian plus pseudopotential terms, and the statistics differ: a few exact stencil coefficients repeat in every column, alongside a smooth diagonal potential and a long tail of nonlocal projector values.

## Source and rights

- Source: SuiteSparse Matrix Collection, group PARSEC (<https://sparse.tamu.edu/PARSEC?per_page=All>, 21 matrices, ids 1348-1368, all dated 2005).
- Resources: `https://sparse.tamu.edu/MM/PARSEC/<name>.tar.gz`, which 301-redirects to the collection's Cloudflare R2 bucket. The redirect is followed, not hardcoded. 21 tarballs, 465,618,064 bytes, each pinned by exact size and R2 ETag (plain MD5, or multipart MD5-of-8-MiB-parts with a `-N` suffix). Observed SHA-256s go to `SHA256SUMS.observed`.
- License: CC BY 4.0. <https://sparse.tamu.edu/about>: "This website software (except for ssget) is under the MIT License. The matrices themselves are under the CC-BY 4.0 License." The page also permits modification provided the changes are stated. `download.sh` re-checks the sentence on every run.
- No restriction at group level. The PARSEC group description holds only the contributor note (Zhou, Saad, Tiago, Chelikowsky) and literature references. This is unlike the blocked `suitesparse_semiconductor_device_jacobian_values_f64` (Schenk groups, Basel research-only clause). Each tarball contains only `<name>/<name>.mtx`, whose header carries UF collection metadata and no license notes.
- Attribution: Davis & Hu, ACM TOMS 38(1), 2011; Kolodziej et al., JOSS 2019; the PARSEC contributors; Chelikowsky, Troullier & Saad, PRL 72:1240 (1994). The CC BY modification statement (value column only, re-encoded as exact binary64) is in the manifest and README.

## Shape and conversion

- Natural record: one PARSEC matrix (one `.mtx` file). Sample = its stored value column, lower triangle, in Matrix Market column-major order. Each column starts with its diagonal entry, followed by the off-diagonal entries.
- Conversion: each decimal token goes through `float()` into IEEE-754 binary64 and is written as `<d` in file order. No rounding, scaling or reordering. Row and column indices and header metadata are not emitted.
- Build checks: `coordinate real symmetric` banner; pinned n, nnz and stored counts with 2·stored = nnz + n; strict lower-triangle column-major order with the diagonal first in each column; exactly n diagonals; finite values; decimal round-trip of every token (0 failures); top-value fill < 80%.
- Verify: an independent struct-based re-decode with per-sample SHA-256 comparison, plus checks on index and manifest totals, ≥1,000 distinct values per sample, fill, and sign mix.

## Accepted output

- Samples: 21 (all 21 PARSEC matrices)
- Primary values: 58,487,914
- Primary bytes: 467,903,312
- Smallest sample: Si2, 9,285 values
- Median sample: Si34H36, 2,626,974 values
- Largest sample: Ga41As41H72, 9,378,286 values
- Value range: -89.73 to 118.48 (Rydberg-scale)
- Distinct values per sample: 1,637 (Si2) to 4,665,454 (Si41Ge41H72)
- Top single value fill: 5.5% to 16.5% (CO)
- Aggregate decoded SHA-256: `00bd6be5394f6613bdd6b636da2ea59905c718882ffd00efbc5c63ccc7de0cce`
- Strict v2 (driver, 21-matrix build): OK. Nearest `local:nyu_abc_cad_step_cartesian_point_xyz_f64` at fdist 0.174. best_bf 5.13 (top op `zl.range_pack`), transformer gap -5.17%. No redundant series, sibling clones or fill warnings. The README's Strict v2 table gives the earlier 20-matrix numbers and is labelled as such.

## Judge checks

- `python3 tools/autocollect/gate.py staging/suitesparse_parsec_dft_hamiltonian_values_f64`: PASS, no warnings.
- `bash staging/.../verify.sh` re-run by the judge: exit 0, `verify_ok samples=21 values=58487914 bytes=467903312`, aggregate SHA-256 equal to `ingest_stats.json`.
- `build.sh` uses only `.data/downloads/...`; the parser makes no network calls.
- Bytes (struct and array, run from `/tmp/autocollect/<id>/`):
  - The first 30 values of six matrices show the expected diagonal-then-stencil motif, for example SiH4 15.889, -3.0476, 0.4762, -0.0941, 0.0159, ….
  - 300 random positions per matrix (6,300 total) matched the `.mtx` tokens exactly.
  - No zeros, integers or non-finite values; 43-52% negative.
  - Width honesty: in a ~200k-value subsample per matrix, 0% of values are exactly representable in float32, and all 256 low-byte patterns occur.
  - All 21 sample SHA-256s are unique.
- Same-grid near-duplicate check, Ge87H76 vs Ge99H100 (both n = 112,985):
  - Diagonal: 0% positional or set equality, mean |Δ| 0.062.
  - Off-diagonal: 93% of Ge99H100's values occur in Ge87H76's off-diagonal set (shared stencil and projector values on a common grid).
  - Positional equality over the whole stream: 8%.
  - Distinct physical records. Ga3As3H12/GaAsH6 share only the 6 stencil values.
- Interleave advisory (lag 2, ratio 0.0028): a false positive. The alternating-sign stencil coefficients cross the sign bit at every lag-1 step when compared as raw u64 patterns. The series is a single scalar quantity (matrix entries) in native storage order, so de-interleaving would be an arbitrary remap.
- Rights: I read the downloaded `about.html` license paragraph and fetched the PARSEC group page myself; neither has a research-only or other restrictive clause. No credentials in scripts, no personal data.
- Novelty: `novelty.py --url` crashes on an unrelated malformed recipe URL, so I grepped `datasets/`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` for sparse.tamu.edu, SuiteSparse and PARSEC. Only the blocked Schenk candidate matched.
  - `--terms`: only the NIST bcsstk Matrix Market recipe (same modality) and 16-bit downstream bcsstk gap families matched.
  - `--type`/`--instrument`/`--archive`: 0 matches.
  - Labelled `new_content_same_modality`.
