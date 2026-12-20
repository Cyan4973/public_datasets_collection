# SuiteSparse Matrix Collection, kind 'chemical process simulation problem' (Grund/WIAS-Bayer AG, Zitney/Cray, VanVelzen/VORtech-Technip ethylene plant, Mallya/Stadtherr UIUC light-hydrocarbon recovery; CC BY 4.0): Equation-Based Flowsheet Newton Jacobian Matrices, Stored Nonzero Values per Matrix, Native 8-17-Digit Float64

- Candidate id: `suitesparse_chemical_process_jacobian_values_f64`
- Width: float64
- Quantity: Stored nonzero entries of chemical-process flowsheet simulator Jacobians: partial derivatives of material/energy-balance, equilibrium and rate equations with respect to stream variables. Many entries are exact structural +/-1 coefficients, mixed with thermodynamic sensitivities spanning about 1e-7 to 1e5 in magnitude.
- Source: https://sparse.tamu.edu/VanVelzen
- Resources: https://sparse.tamu.edu/files/ssstats.csv, https://sparse.tamu.edu/Grund, https://sparse.tamu.edu/Zitney, https://sparse.tamu.edu/VanVelzen, https://sparse.tamu.edu/Mallya, https://sparse.tamu.edu/MM/VanVelzen/Zd_Jac3.tar.gz, https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/MM/Grund/bayer01.tar.gz, https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/MM/Zitney/radfr1.tar.gz, https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/MM/Mallya/lhr71.tar.gz
- License: CC BY 4.0
- License evidence: https://sparse.tamu.edu/about
- License quote: This website software (except for ssget) is under the MIT License. The matrices themselves are under the CC-BY 4.0 License.
- Natural record: One matrix, i.e. one Matrix Market .mtx file per tarball: the stored value column, in file order. For the Zitney sequence tarballs (extr1b, hydr1c), each member Jacobian is its own record.
- Estimated samples: 33
- Estimated primary values: 12,500,000
- Estimated download bytes: 140,000,000
- Estimated primary bytes: 100,000,000
- Decode path: download.sh: curl https://sparse.tamu.edu/MM/<Group>/<name>.tar.gz. It 301-redirects to the R2 mirror; follow the redirect and pin size and ETag. build: stdlib tarfile+gzip, parse the Matrix Market coordinate real general header, take the third token of each entry line, decode it token-exactly with float() and write struct '<d'. This is the same pattern as the accepted suitesparse_parsec/sandia/tsopf recipes.
- Novelty kind: new_quantity
- Measurement type: chemical_process_jacobian_matrix
- Instrument line: Equation-oriented chemical process flowsheet simulators (SPEEDUP/Bayer AG via F. Grund WIAS; Cray chemical-engineering codes, S. Zitney; VORtech/Technip ethylene-plant solver, N. van Velzen; UIUC light-hydrocarbon recovery models, Mallya/Stadtherr)
- Archive collection: suitesparse_matrix_collection
- Novelty evidence: novelty.py --terms bayer01 lhr71 radfr1 Zd_Jac rdist VanVelzen Mallya Zitney: no match anywhere. --type chemical_process_jacobian_matrix: 0 families. The only families in the same archive are PARSEC (OK), TSOPF (STRONG) and Sandia Xyce (STRONG). The HB impcol/west and Bai bwm matrices are excluded because they overlap the downstream NIST Matrix Market family.
- Homogeneity: One SuiteSparse kind and one generation process (flowsheet Newton Jacobians). Selection: Grund bayer01-10, b2_ss, b_dyn; Zitney extr1, hydr1, radfr1, rdist1, rdist2, rdist3a plus the extr1b/hydr1c sequence members; VanVelzen std1_Jac2/3 and Zd_Jac2/3/6. Exclude the VanVelzen *_db matrices (diagonal-block duplicates) and the Mallya *c near-duplicates. Mallya values carry about 7-8 significant digits; drop Mallya if those values prove float32-representable.
- Risks: VanVelzen dominates the volume (about 8M values in 5 matrices), so successive-iteration siblings need an overlap check. Possible Strict v2 proximity to the Sandia circuit Jacobians. Explicit stored zeros need a documented policy. No restrictive terms appear on any of the four group pages.
- Probe evidence: 2026-12-20: ssstats.csv lists 68 matrices of kind 'chemical process simulation problem' (19.35M nnz). 32 KB range GETs on radfr1, lhr34, bayer01 and Zd_Jac3 returned HTTP 206, and partial gunzip shows values such as '.3059586451297', '.0081539173', '7.000000000000007e-6' and '-110689.0304812317'. HEAD on 35 selected tarballs gives 140.5 MB in total.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_64bit/scout.20261220_000308_336285.jsonl`).
