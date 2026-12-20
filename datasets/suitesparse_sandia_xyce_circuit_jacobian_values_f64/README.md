# SuiteSparse Sandia Xyce circuit-simulation Jacobian values (float64)

This recipe collects the stored matrix entries of the SuiteSparse Matrix
Collection's **Sandia** group (<https://sparse.tamu.edu/Sandia?per_page=All>,
192 matrices). R. Hoekstra (Sandia National Laboratories) contributed all of
them. They are Newton Jacobians exported by **Xyce**, Sandia's parallel
SPICE-class analog circuit simulator: modified-nodal-analysis (MNA) matrices
whose entries are device conductance stamps in siemens, transient
capacitance/dt stamps, gmin leakage terms (around 1e-18) and exact +/-1
voltage-source/inductor incidence entries.

Each sample is one matrix: the value column of `<name>/<name>.mtx`, in file
(column-major) order, as little-endian IEEE-754 binary64. There are two
primary series, split by submission because the two submissions differ in
print precision and in explicit-zero storage:

| series | matrices | character |
|---|---|---|
| `xyce_seq2003_jacobian_values_f64` | 160 kept of 186 from the 2003 submission (ids 984-1169) | Newton-step sequences of 4 circuits: `init_adder1` + `adder_dcop_01..69`, `adder_trans_01/02`, `fpga_dcop_01..51`, `fpga_trans_01/02`, `oscil_dcop_01..57`, `oscil_trans_01`, `mult_dcop_01..03`. 1,544 to 193,276 values per matrix. Tokens have 14 significant digits; no explicit zeros. |
| `xyce_asic2006_jacobian_values_f64` | 6 from the 2006 submission (ids 1415-1420) | `ASIC_100k`, `ASIC_100ks`, `ASIC_320k`, `ASIC_320ks`, `ASIC_680k`, `ASIC_680ks`. 578,890 to 3,871,773 stored values per matrix. Tokens have 15-17 significant digits; explicit stored zeros make up 0-32% of entries. |

Realized output: 166 samples (160 + 6), 13,813,529 values, 110,508,232
bytes (seq2003: 1,616,356 values, 12,930,848 bytes; asic2006: 12,197,173
values, 97,577,384 bytes). With nothing dropped it would be 192 matrices,
13,997,425 values, 111,979,400 bytes. The download is 74,176,566 bytes (all 192 tarballs) plus
the about page and the group page.

## Duplicate policy (please read)

The 2003 matrices are "Subsequent Circuit Simulation Problem" sequences:
consecutive Newton/continuation steps of the same circuit, with the same
or nearly the same sparsity pattern. The build keeps them as published
unless they repeat earlier material. The deterministic rule is applied in the
pinned sequence order and implemented independently in build and verify:

1. **Exact duplicates**: a matrix whose decoded value stream is
   byte-identical to an earlier kept matrix is dropped. The author probe
   found `adder_dcop_01` identical to `init_adder1`, which the matrix-page
   notes name as the first matrix of the adder chain (the tarballs differ
   only in header names).
2. **Near duplicates**: within one circuit (adder, fpga, oscil, mult; dcop
   and trans steps together), a matrix is dropped when at least **80%** of
   its stored entries have the bit-identical value at the same (i, j) in
   some earlier kept matrix of that circuit. Each ASIC matrix is its own
   circuit.

Author-phase measurement on 23 of the 186 sequence files (pairwise, with
zstd -19 gain = extra compressed bytes when the second matrix is appended
to the first, divided by the second matrix's own compressed size):

| pair | entries equal at same (i,j) | zstd gain |
|---|---|---|
| init_adder1 vs adder_dcop_01 | 100% (byte-identical) | 0.2% |
| adder_dcop_01 vs 02 / 02 vs 10 / 10 vs 35 | 0.2% / 0.6% / 1.3% | ~100% |
| adder_dcop_35 vs 68 | 10.7% | 90% |
| adder_dcop_68 vs 69 | 83.7% (dropped by the rule) | 23% |
| fpga_dcop_01 vs 02 / 25 vs 51 | 28% / 48% | 100% / 78% |
| oscil_dcop_01 vs 02 / 30 vs 57 | 61% / 71% | 69% / 56% |
| adder_trans_01 vs 02 | 43% | 50% |
| mult_dcop_01 vs 02 / 02 vs 03 | 0.3% / 6.7% | 100% / 92% |

Most consecutive steps therefore add half or more new compressed content:
the gmin/source-stepping continuation moves the nonlinear device
conductances substantially between steps. Late, nearly converged steps can
be close copies, and the 80% rule removes those. The realized kept and
dropped lists, with reasons, are in
`.data/filtered/<id>/ingest_stats.json` and in the build log. The
counts in the manifest are the realized output.

**Realized drops (full build):** 26 of 186. `adder_dcop_01` is
byte-identical to `init_adder1`. The other 25 are near-duplicates at the
converged tails of the continuation chains: `adder_dcop_62..69` vs
`adder_dcop_61`, `fpga_dcop_39..51` vs `fpga_dcop_38` and
`oscil_dcop_54..57` vs `oscil_dcop_53`, with agreement 0.80-0.82. Every
tail is measured against the last kept step, so no long chain of small
increments gets through. Among the 160 kept sequence matrices, the maximum
agreement with an earlier kept matrix of the same circuit has these
quantiles: median 0.44, p75 0.66, p90 0.75, max 0.795. The rule is a hard
cutoff. The oscil chain approaches it smoothly: `oscil_dcop_41..53` sit at
0.75-0.795 and are kept. The oscil matrices hold about 1.5k values each, so
this changes almost no bytes either way.

Within the kept steps of a circuit, the linear stamps (resistor
conductances, +/-1 incidences) still recur. That is the run-heavy,
low-cardinality character of this material and is not removed. A
compressor sees it as cross-record redundancy, much like repeated
substructures across PARSEC molecules.

## Material character

- The values are mixed-sign and range over about 1e-23 to 1e6 in
  magnitude; the oscil circuit carries +/-1e6 large-conductance stamps.
  Exact 0, +1 and -1 appear alongside full-mantissa doubles.
- 2003 tokens look like `1.7913656503184e-5` and `.36363636363636` (14
  significant digits; one probed token had 17, `2.4638834713740997e-10`).
  The decoded values are ordinary full-mantissa binary64: only 0.1-2.2% are
  float32-exact in the adder/fpga/mult probes, and 33-44% in the small
  oscil circuit with its many +/-1 and 1e6 entries.
- 2006 ASIC tokens look like `.00038333333333333334` and
  `-9.999999999999999e-19`, at 15-17 significant digits. In the 2 MB
  compressed heads probed, ASIC_100k had 25,018 distinct values among
  398,281 and ASIC_100ks had 13,885 among 321,045.
- Explicit stored zeros (ASIC only) are kept: they are stored entries of
  the published Xyce stamp pattern, as in the accepted TSOPF recipe.
  Their per-matrix share is 1.4% (ASIC_100k), 0% (100ks), 26.7% (320k),
  28.0% (320ks), 31.8% (680k) and 27.3% (680ks), well below the 80% fill
  limit that build and verify enforce.

## Run

```bash
bash staging/suitesparse_sandia_xyce_circuit_jacobian_values_f64/download.sh
bash staging/suitesparse_sandia_xyce_circuit_jacobian_values_f64/build.sh
bash staging/suitesparse_sandia_xyce_circuit_jacobian_values_f64/verify.sh
```

`download.sh` fetches `https://sparse.tamu.edu/MM/Sandia/<name>.tar.gz`. These
URLs 301-redirect to the collection's Cloudflare R2 bucket; the redirect is
followed, not hardcoded. Each file is fetched with resumable curl (`-C -`,
retries and a stall-based speed limit) into a `.part` file, then checked for:

- the exact byte size and R2 ETag;
- the `coordinate real general` banner;
- the `% name: Sandia/<name>` and `% author: R. Hoekstra` headers;
- the pinned size line.

The script re-checks the CC-BY 4.0 sentence on the about page. It also
checks that the Sandia group page carries its description and no
research-only, non-commercial or no-redistribution wording. It writes
`SHA256SUMS.observed`.

`build.sh` streams each member through Python `tarfile`, with no extraction
to disk, and enforces:

- the banner, the pinned n and the stored count;
- nonzero count equal to the listed nnz;
- index bounds and strict column-major order;
- finite values;
- an exact decimal round trip for every token: the token must equal the
  shortest repr, `%.16g` or `%.17g` rendering of its decoded value. The
  exception is subnormal values (0 < |x| < 2^-1022), which have too few
  significand bits for a 6-digit token such as `-1.33398e-322` to
  re-render. For those, the build requires only that `float(token)` gives
  the stored value. The build found 40 such entries, in adder_dcop_03/07/09/12
  and fpga_dcop_07, and `ingest_stats.json` counts them per matrix. They are
  kept as the subnormal doubles that the decimal tokens denote.

It then applies the duplicate rule and writes the kept samples, the index
and `ingest_stats.json`.

`verify.sh` decodes each member again through an independent text-mode
`struct` path and recomputes the duplicate decisions with a separate
`(i,j) -> bytes` implementation. It checks:

- the kept set and order against the index, and the dropped set against
  `ingest_stats.json`;
- every sample SHA-256;
- the per-series manifest totals;
- finiteness, at least 100 distinct values per sample, fill below 80%,
  mixed signs, and pairwise-distinct sample hashes.

Logs go to `.data/logs/suitesparse_sandia_xyce_circuit_jacobian_values_f64/`.

## Novelty

This is a new quantity in the existing sparse-matrix-values modality, not a
new modality. The nearest local families are:

- `suitesparse_tsopf_power_network_kkt_values_f64` (same archive): power
  system optimization KKT/Newton matrices.
- `suitesparse_parsec_dft_hamiltonian_values_f64` (same archive):
  real-space DFT Hamiltonians.
- `nist_matrix_market_sparse_matrices`: Harwell-Boeing structural matrices.

Circuit-simulation MNA Jacobians are a distinct generation process: device
model conductances plus gmin and unit incidences, with Newton-step
sequences. No local recipe, registry entry or downstream family covers the
Sandia group or Xyce.

Strict v2 (`tools/autocollect/strict_v2.py gate`, build phase) gives the
verdict **STRONG**, with no redundant series and no sibling clones between
the two series:

| series | best_bf | top op | nearest family | fdist | d_bf | c_top3 |
|---|---|---|---|---|---|---|
| seq2003 | 2.59 | zl.range_pack | `nist_matrix_market_sparse_matrices` / `tr_train:nist_matrix_market_sparse_f64` | 0.1505 | 0.204 | 0.240 |
| asic2006 | 21.35 | zl.sparse_num | `nasa_fits_sample_image_planes` / `tr_ood:fits_scaled_image_pixels_f64` | 0.543 | 0.074 | 0.299 |

The nearest-neighbour list for seq2003 does not include TSOPF or PARSEC.
For asic2006, TSOPF (`tsopf_rs_values_f64`) is at fdist 0.709, d_bf 1.59.
The seq2003 fdist to NIST Matrix Market (0.1505) sits right at the 0.15
feature threshold. It is not a clone, because d_bf and c_top3 are far above
their 0.05 and 0.10 thresholds. The gate also reports small interleave
hints, which are not failures: seq2003 lag 7 ratio 0.047, asic2006 lag 6
ratio 0.14. These come from the repeating stamp structure along MNA
columns, not from interleaved fields.

## License and attribution

The SuiteSparse about page (<https://sparse.tamu.edu/about>) says: "This
website software (except for ssget) is under the MIT License. The matrices
themselves are under the CC-BY 4.0 License." The Sandia group page carries
only "Circuit simulation matrices from Sandia National Laboratory." and no
additional terms. This differs from the blocked Schenk_* groups, whose
pages reproduce a research-only clause.

Please cite:

- T. A. Davis and Y. Hu, *The University of Florida Sparse Matrix
  Collection*, ACM TOMS 38(1), 2011, doi:10.1145/2049662.2049663;
- Kolodziej et al., *The SuiteSparse Matrix Collection Website Interface*,
  JOSS 4(35):1244, 2019;
- the contributor R. Hoekstra, Sandia National Laboratories (Xyce).

Modification statement required by CC BY: only the value column of each
matrix is kept, re-encoded as exact little-endian binary64. Indices, header
metadata, RHS members and duplicate matrices are dropped; the values are
otherwise unchanged.
