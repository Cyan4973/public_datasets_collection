# SuiteSparse Matrix Collection Goodwin Group (Ralph Goodwin, UIUC Chemical Engineering; CC BY 4.0): Finite-Element Navier-Stokes / Transport Newton Matrices (Goodwin_010 to Goodwin_127 mesh family from 2018, plus the 1995 goodwin and rim matrices), Stored Entries per Matrix, Low-Cardinality 13-16-Digit Float64

- Candidate id: `suitesparse_goodwin_fem_navier_stokes_values_f64`
- Width: float64
- Quantity: Numerical values of the assembled finite-element Newton-iteration matrices from Navier-Stokes and similar transport discretisations on various geometries. They are unsymmetric, and every nonzero is stored.
- Source: https://sparse.tamu.edu/Goodwin
- Resources: https://sparse.tamu.edu/MM/Goodwin/Goodwin_017.tar.gz, https://sparse.tamu.edu/MM/Goodwin/Goodwin_127.tar.gz, https://sparse.tamu.edu/files/ssstats.csv, https://sparse.tamu.edu/about
- License: CC-BY-4.0
- License evidence: https://sparse.tamu.edu/about
- License quote: This website software (except for ssget) is under the MIT License. The matrices themselves are under the CC-BY 4.0 License.
- Natural record: One matrix: all stored values of one Goodwin/<name> Matrix Market file, in stored coordinate order.
- Estimated samples: 12
- Estimated primary values: 14,400,000
- Estimated download bytes: 75,000,000
- Estimated primary bytes: 115,300,000
- Decode path: curl -L https://sparse.tamu.edu/MM/Goodwin/<name>.tar.gz for the 12 real matrices in ssstats.csv (goodwin, rim, Goodwin_010/013/017/023/030/040/054/071/095/127). Read <name>/<name>.mtx with stdlib tarfile+gzip and parse the 'coordinate real general' lines 'i j value'. float(value) is exact for the 13-16 digit decimals. Pack '<d' in file order and check the count against the header.
- Novelty kind: new_quantity
- Measurement type: fem_cfd_newton_matrix
- Instrument line: Ralph Goodwin (UIUC) finite-element Navier-Stokes/transport solver
- Archive collection: suitesparse_matrix_collection
- Novelty evidence: novelty.py --terms Goodwin / FIDAP / DRIVCAV: no matches, and grep -i goodwin across datasets/, staging/, the registry and the ledger finds nothing. None of the SuiteSparse families in the corpus (PARSEC DFT, Sandia circuits, TSOPF power KKT, chemical-process Jacobians) is an FE CFD matrix. The 2018 Goodwin_0xx matrices postdate the NIST Matrix Market, and goodwin.rua came from the UF collection, not the NIST Harwell-Boeing sets.
- Homogeneity: One author and one discretisation (FE Navier-Stokes/transport, Newton matrices, unsymmetric), all labelled 'computational fluid dynamics'. Probes: Goodwin_017 (97,773 values) and Goodwin_023 (182,168 values) have f32-exact share 0.2-0.3%, distinct-value share only 0.7-0.9%, and zlib 28-29x / xz 50-51x. The exact-repeat motifs are mesh-regular element contributions (0.02777777777778 and -0.05 appear 1,156/2,116 times, and mesh-size-dependent ±0.0006727036587904 appears 1,024 times). This is a distinct low-cardinality, high-compressibility float64 regime, not widened integer codes.
- Risks: (1) 10 of the 12 matrices are one geometry family refined across mesh sizes, so samples may be statistically similar to each other. goodwin and rim (1995) add distinct problems. (2) Only 12 samples, which is the full natural population. (3) Goodwin_127 alone is about 5.8M values (46 MB), so the volume is dominated by the largest refinements. That is acceptable under collect-not-prepare. (4) Values print with 13 significant digits (e.g. 0.02777777777778), so f64 is the honest container, but the precision is below full double. (5) The top single value is under 1.2% in the probes, so no fill warning is expected.
- Probe evidence: 2026-12-20: sparse.tamu.edu/Goodwin group page reads 'Fluid mechanics matrices from Ralph Goodwin ... Finite element discretization of the Navier-Stokes and similar transport equations on various geometries' and contains no research-only or licence restriction text. Downloaded Goodwin_017.tar.gz (497,151 B) and Goodwin_023.tar.gz (936,228 B) through the 301 redirect to the r2.dev mirror and parsed them with the stdlib: n=97,773 and 182,168 values, stats as above. ssstats.csv: Goodwin group 12 real matrices, total nnz 14,415,929.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_64bit/scout.20261220_015812_590883.jsonl`).
