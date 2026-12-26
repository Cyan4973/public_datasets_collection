# SuiteSparse vanHeukelum 'cage' DNA-Electrophoresis Markov-Chain Transition Matrices (A. van Heukelum, Utrecht; CC BY 4.0): Stored Transition-Probability Values of cage5..cage14 (cage15 as a Bounded Leading Prefix), a Low-Cardinality Dictionary of Full-Mantissa Doubles, One Matrix per Sample, Float64

- Candidate id: `suitesparse_vanheukelum_cage_dna_electrophoresis_markov_transition_values_f64`
- Width: float64
- Quantity: Transition probabilities (dimensionless, 0..1) of the cage model of DNA polymer reptation in gel electrophoresis: one Markov chain per polymer length (cage<n> = n monomers). Each value is a stored entry of the column-oriented transition matrix: diagonal stay probabilities such as .888888888888889 and off-diagonal hop probabilities such as .0166728149143527. Values are printed as 15-16 significant digits and parsed to Float64 in stored order.
- Source: https://sparse.tamu.edu/vanHeukelum
- Resources: https://sparse.tamu.edu/MM/vanHeukelum/cage5.tar.gz, https://sparse.tamu.edu/MM/vanHeukelum/cage9.tar.gz, https://sparse.tamu.edu/MM/vanHeukelum/cage11.tar.gz, https://sparse.tamu.edu/MM/vanHeukelum/cage14.tar.gz, https://sparse.tamu.edu/MM/vanHeukelum/cage15.tar.gz, https://sparse.tamu.edu/files/ssstats.csv
- License: CC BY 4.0
- License evidence: https://sparse.tamu.edu/about
- License quote: This website software (except for ssget) is under the MIT License. The matrices themselves are under the CC-BY 4.0 License.
- Natural record: One cage<n> matrix (one polymer length), i.e. all stored values of <name>/<name>.mtx in Matrix Market file order.
- Estimated samples: 11
- Estimated primary values: 85,000,000
- Estimated download bytes: 420,000,000
- Estimated primary bytes: 680,000,000
- Decode path: curl the tar.gz, then stdlib tarfile+gzip streaming read. Skip '%' header lines and the 'nrows ncols nnz' line, then parse the third token of each 'i j v' line with float(). Pack '<d'. For cage15 (99.2M nnz, 418 MB tarball), stop after a fixed leading count of entries (e.g. 50M) so the total stays well under the 1 GB cap; the streaming read lets download.sh fetch only a byte-range prefix if desired.
- Novelty kind: new_quantity
- Measurement type: markov_chain_transition_probability_matrix
- Instrument line: van Heukelum cage DNA-electrophoresis reptation Markov model (Utrecht University)
- Archive collection: suitesparse
- Novelty evidence: novelty.py --terms vanHeukelum cage15 electrophoresis: no URL, registry, ledger or downstream match (the only 'electrophoresis' hit is an unrelated ABI capillary-trace i16 recipe). Accepted SuiteSparse f64 families are PARSEC, TSOPF, Xyce, chemical-process and Goodwin; economic was rejected and Schenk_ISEI blocked; none of these is a Markov or stochastic matrix. The measurement type 'markov_chain_transition_probability_matrix' is absent from --vocabulary; the nearest are atomic_transition_matrix_element (Rydberg dipoles) and the accepted SuiteSparse Jacobian/Hamiltonian types.
- Homogeneity: One generator (van Heukelum's cage reptation model), one quantity (transition probability), one stored format, varying only in polymer length n. Measured regime: cage9 has 41,594 values with only 195 distinct, 0% float32-exact, zlib 13.2x. cage11 has 559,722 values with 297 distinct, 0% float32-exact, zlib 15.5x, range 0.01364..0.91815. Top values repeat thousands of times (0.0166728149143527 x9478). Suggest dropping cage3/cage4 (19 and 49 entries) as too tiny.
- Risks: (1) Only about 11 natural samples (the source is limited). They come from one model at growing sizes, which a judge could call a near-duplicate size sequence; the values differ across n, though (195 vs 297 distinct dictionaries). (2) cage15 alone is 794 MB of f64, so it must be prefix-bounded or excluded (cage5..14 total about 299 MB from about 167 MB of downloads). (3) Strict v2 might find a close dictionary-like f64 neighbour (e.g. low-level JWST or IMAP dictionaries), but its probability-simplex value range and ~200-300-level full-mantissa alphabet are unusual. (4) The values are 15-significant-digit decimal text; they were computed in double and 0% are float32-exact, so the width is honest.
- Probe evidence: HEAD -L content-length: cage5 1,495; cage9 181,536; cage10 647,278; cage11 2,473,855; cage12 8,965,754; cage13 33,100,233; cage14 121,196,637; cage15 418,138,521 (pub R2 redirect, HTTP 200). I downloaded cage9 and cage11 (2.6 MB) and parsed them: header '%%MatrixMarket matrix coordinate real general', dims 3534x3534 nnz 41594 and 39082x39082 nnz 559722, statistics as above. ssstats.csv (31-Oct-2023) lists cage3..cage15 nnz 19..99,199,551. The about page states CC-BY 4.0 for the matrices; the vanHeukelum group page has no restrictive terms (unlike Schenk_ISEI).

Proposed by the autocollect scout on 2026-12-25 (transcript `.data/pipeline/logs/scout_64bit/scout.20261225_221918_551607.jsonl`).
