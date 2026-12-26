# SuiteSparse FlowIPM22 (Gao, Kyng, Spielman 2022; CC BY 4.0): Weighted Graph-Laplacian Matrices from Newton Steps of a Short-Step Interior-Point Max-Flow Solver on uni_chimera Graphs i1-i5 (23 IPM-Sequence Laplacians per Graph across eps 1e-5..0.1), Stored Lower-Triangle Values, One Laplacian per Sample, Float64

- Candidate id: `suitesparse_flowipm22_uni_chimera_maxflow_ipm_newton_laplacian_values_f64`
- Width: float64
- Quantity: Entries of symmetric diagonally-dominant graph Laplacians L = B^T D B, where D holds the IPM barrier edge conductances at one Newton step: positive diagonal degrees and non-positive off-diagonal conductances. The values cluster tightly near simple levels (1.4999999965431976, -.4999999979554852) with 1e-9-scale IPM perturbations carried in the low mantissa bits, plus tiny 1e-8-scale conductances on near-saturated edges. 16-17 significant digits are parsed to Float64.
- Source: https://sparse.tamu.edu/FlowIPM22
- Resources: https://sparse.tamu.edu/MM/FlowIPM22/uni_chimera_i1.tar.gz, https://sparse.tamu.edu/MM/FlowIPM22/uni_chimera_i2.tar.gz, https://sparse.tamu.edu/MM/FlowIPM22/uni_chimera_i3.tar.gz, https://sparse.tamu.edu/MM/FlowIPM22/uni_chimera_i4.tar.gz, https://sparse.tamu.edu/MM/FlowIPM22/uni_chimera_i5.tar.gz, https://sparse.tamu.edu/files/ssstats.csv
- License: CC BY 4.0
- License evidence: https://sparse.tamu.edu/about
- License quote: The matrices themselves are under the CC-BY 4.0 License.
- Natural record: One IPM Newton-step Laplacian, i.e. one .mtx member of a uni_chimera_iK tarball: the primary matrix or one of its aux sequence matrices, originally ipmMat/uni_chimera.n100000.iK.eps<e>.<step>.mm. There are 23 per graph (eps 1e-5 x3 steps, 1e-4/1e-3/1e-2/0.1 x5 steps).
- Estimated samples: 115
- Estimated primary values: 85,000,000
- Estimated download bytes: 590,000,000
- Estimated primary bytes: 680,000,000
- Decode path: Stream each tar.gz with stdlib tarfile. For each .mtx member, skip '%' lines and the dims line, take float() of the third token per line, and pack '<d'. The members are ordinary Matrix Market 'coordinate real symmetric' text (verified on the first member). If the per-recipe cap requires it, drop i1 (the largest, 184 MB tarball) or keep every other eps level rather than truncating matrices.
- Novelty kind: new_quantity
- Measurement type: ipm_newton_graph_laplacian_matrix
- Instrument line: Gao-Kyng-Spielman short-step interior-point max-flow solver (FlowIPM22)
- Archive collection: suitesparse
- Novelty evidence: No local recipe, registry row or pipeline row mentions FlowIPM22, Spielman or chimera (grep of attempts/dataset_status.tsv and pipeline/candidates.tsv). Accepted SuiteSparse families cover Jacobians, Hamiltonians and KKT systems, not optimisation-path Laplacians. SNAP/LAW graph recipes are integer index or pointer arrays at 16/32 bits. No 'graph_laplacian' measurement type exists in --vocabulary.
- Homogeneity: One generator (the Gao-Kyng-Spielman short-step max-flow IPM), one graph class (uni_chimera, n=100,000), and one quantity (Laplacian entries at a Newton step). I propose excluding the Spielman_k* grid-graph sequences (different graph class, and multi-GB tarballs). Probe of the first uni_chimera_i5 member (eps 1e-5, step 1; 290,225 parsed values): 254,980 distinct, float32-exact share 6.9e-5, 68% negative, binary exponents concentrated in {-1,0,1,2} with a 1e-8 tail (exponents -26/-25), zlib 1.76x. That is a near-lattice-with-perturbation regime, not a generic bell-shaped noisy float.
- Risks: (1) Only the first matrix of one tarball was inspected; later steps and larger eps may spread the values further from the 0.5/1.5 levels, so the builder should verify per-eps statistics. (2) Downloads are large (about 590 MB for i1-i5) and the gzip stream cannot be seeked, so per-member extraction must stream. (3) Consecutive Newton steps share the sparsity pattern and have similar values; the builder should check that no two members are byte-near-duplicates (the Xyce precedent dropped converged-tail members). (4) zlib 1.76x sits above the saturated 1.14-1.38x cluster but below 2x, so a Strict v2 collision with SuiteSparse FEM/Jacobian values remains possible.
- Probe evidence: HEAD -L content-lengths: uni_chimera_i1 184,077,129; i2 113,177,108; i3 88,284,576; i4 130,433,080; i5 74,206,088; Spielman_k100 29,131,901. A 3 MB range GET of uni_chimera_i5.tar.gz decompressed to an 8.9 MB tar prefix: PAX header, then uni_chimera_i5/uni_chimera_i5.mtx, '%%MatrixMarket matrix coordinate real symmetric', 'id: 2904', 'author: Y. Gao, R. Kyng, D. Spielman', 'aux: A', with 23 listed sequence matrices, dims '100000 100000 299991'. The group page describes 'Laplacians from Newton-Steps of Maxflow Short-step IPM on Chimera Graphs' and has no restrictive terms. The about page puts the matrices under CC-BY 4.0.

Proposed by the autocollect scout on 2026-12-25 (transcript `.data/pipeline/logs/scout_64bit/scout.20261225_221918_551607.jsonl`).
