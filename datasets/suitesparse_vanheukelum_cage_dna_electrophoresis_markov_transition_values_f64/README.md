# SuiteSparse vanHeukelum Cage DNA-Electrophoresis Markov Transition Probabilities (float64)

This recipe collects the stored entries of the vanHeukelum `cage<L>` matrices from the
[SuiteSparse Matrix Collection](https://sparse.tamu.edu/vanHeukelum) (Alexander van Heukelum,
Utrecht University). Each matrix is the column-stochastic transition-probability matrix of the
*cage model* of DNA gel electrophoresis for one polymer length L: a charged polymer reptating through
a gel, modelled as a random walk on a cubic lattice with kinks, field E = (0.1, 0.1, 0.1) along the
body diagonal, with states being equivalence classes of configurations (van Heukelum, Barkema and
Bisseling, J. Comp. Phys. 180, 313-326, 2002). Each kept matrix becomes one raw little-endian
IEEE-754 binary64 sample in one primary series, `cage_markov_transition_probability_values_f64`.

Realized scope (driver build 2026-12-25): 7 samples (cage8 .. cage14), 37,405,192 values,
299,241,536 bytes. cage14 alone holds 27.1M values (217 MB) and stays one sample, per the
collect-not-prepare rule.

- Measurement type: `markov_chain_transition_probability_matrix`.
- Archive collection: `suitesparse_matrix_collection`. Accepted SuiteSparse float64 siblings are
  PARSEC (DFT Hamiltonians), TSOPF (power-network KKT), Sandia Xyce (circuit Jacobians), chemical
  process Jacobians and Goodwin (FEM Navier-Stokes). None is a stochastic / Markov matrix and none
  comes from this contributor. The vanHeukelum group (2003) is not in the 1990s NIST Matrix Market,
  so `nist_matrix_market_sparse_matrices` cannot contain it.

## License

<https://sparse.tamu.edu/about> states: "This website software (except for ssget) is under the MIT
License. The matrices themselves are under the CC-BY 4.0 License." `download.sh` re-checks this
sentence. It also fetches the vanHeukelum group page and checks that it carries the cage-model
description and no research-only, non-commercial, no-redistribution or all-rights-reserved wording
(the clause that blocked the Schenk_* groups). The manifest carries the citation, the contributor
credit, the model reference and the CC BY modification statement.

## Scope decisions

- **Pinned:** cage5 .. cage14 (ids 906-915), 166,630,372 bytes of tarballs. All carry
  `coordinate real general`, kind `directed weighted graph`, date 2003, author A. van Heukelum.
- **cage15 not pinned.** 99,199,551 entries = 793,596,408 bytes of float64. Adding it to cage5..14
  (299,274,352 bytes) gives 1.093 GB, over the 1 GB primary cap. A leading prefix would be an
  incomplete transition matrix (most columns missing), not a natural record, so it is excluded whole.
  The rule is smallest-first fill under the cap; it also avoids a 418 MB download.
- **cage3 / cage4 not pinned:** 19 and 49 entries; they would fail rule 0 like cage5 and cage6.

## Rules (build and verify implement each independently)

Rule order is largest matrix first.

0. **Alphabet floor:** exclude a matrix with fewer than 100 distinct values (probe: cage5 37,
   cage6 65).
1. **Precision:** exclude a matrix when at least 50% of its non-trivial values equal the binary64
   decoding of the shortest decimal that round-trips float32(x). Never fires (max share 0.005).
2. **Identical:** drop a matrix whose `<d` stream is byte-identical to a larger kept one.
3. **Containment:** drop a matrix when at least 50% of its values, as a multiset of binary64 bit
   patterns, are contained in the multiset of one larger kept matrix. Hop probabilities have the form
   (constant x small integer) / L, so a matrix whose L divides a larger L can reuse that alphabet: in
   the probe cage5 is 0.61 contained in cage10 and cage6 0.74 in cage12. By the same arithmetic
   cage7 is largely contained in cage14: the build measured 0.755 and dropped it.

Semantic checks (fatal) on every record: header fields and title (`[DNA electrophoresis, <L>
monomers in polymer...`; the title is cut at 80 columns for L >= 10), size line, stored-entry count,
strict column-major order, index bounds, every value finite and in (0, 1], every token exactly
re-rendered from its binary64 value, and every column summing to 1 within 1e-12.

## Realized decisions (driver build, all ten matrices)

| matrix | values | distinct | top share | float32 share | column-sum error | decision |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| cage5 | 233 | 37 | 0.146 | 0.0043 | 1.3e-15 | excluded (rule 0) |
| cage6 | 785 | 65 | 0.180 | 0.0025 | 6.7e-16 | excluded (rule 0) |
| cage7 | 3,084 | 108 | 0.184 | 0 | 1.3e-15 | dropped (rule 3: 0.755 in cage14) |
| cage8 | 11,003 | 150 | 0.220 | 0.0052 | 1.0e-15 | kept (max containment 0.290 in cage12) |
| cage9 | 41,594 | 195 | 0.228 | 0 | 1.1e-15 | kept (0.174 in cage12) |
| cage10 | 150,645 | 237 | 0.247 | 0.0025 | 8.9e-16 | kept (0.0016) |
| cage11 | 559,722 | 297 | 0.254 | 0 | 8.9e-16 | kept (0.0011) |
| cage12 | 2,032,536 | 350 | 0.265 | 0.0005 | 1.1e-15 | kept (0.0010) |
| cage13 | 7,479,343 | 417 | 0.272 | 0 | 2.0e-15 | kept (0.0008) |
| cage14 | 27,130,349 | 465 | 0.279 | 0.0001 | 1.8e-15 | kept |

Strict v2 gate on the realized 7-sample output (2026-12-25): verdict STRONG, no redundant series,
no sibling clones, no fill warning (mode share 0.275). The nearest family is
`beijing_air_quality_uci:air_no2` at fdist 0.273, with no bruteforce match. The depth-3 bruteforce
best ratio is 30.6 (`zl.tokenize_numeric_sorted`). The production geomean is 26.4, a gap of -11.1%.

## Probe results (cage5..cage12 downloaded to /tmp before authoring, 2026-12-25)

The probe decisions below cover only cage5..cage12; cage13/cage14 were not in the probe set.


| matrix | values | distinct | top share | float32 share | zlib -6 | decision (probe set) |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| cage5 | 233 | 37 | 0.146 | 0.004 | - | excluded (alphabet) |
| cage6 | 785 | 65 | 0.180 | 0.003 | - | excluded (alphabet) |
| cage7 | 3,084 | 108 | 0.184 | 0 | 8.0x | kept (max containment 0.002) |
| cage8 | 11,003 | 150 | 0.220 | 0.005 | 11.2x | kept (0.29 in cage12) |
| cage9 | 41,594 | 195 | 0.228 | 0 | 12.7x | kept (0.17 in cage12) |
| cage10 | 150,645 | 237 | 0.247 | 0.003 | 14.8x | kept |
| cage11 | 559,722 | 297 | 0.254 | 0 | 15.5x | kept |
| cage12 | 2,032,536 | 350 | 0.265 | 0.0005 | 17.7x | kept |

Neighbouring lengths share at most 0.25% of values (multiset), so the samples are not size steps of
one alphabet. Column sums deviate from 1 by at most 1.4e-15. An early Strict v2 gate on cage7..12
gave verdict OK: nearest family `beijing_air_quality_uci:air_no2` at fdist 0.272, no clone, best
depth-3 bruteforce ratio 26.9, production gap -1.5%.

## Caveats

- Small population: one model at 7 kept lengths (the group has 13 matrices). The population is
  exhausted under the cap; the sample count is fixed by the source.
- Sample sizes are very uneven (cage8 is 88 KB, cage14 217 MB), as in the natural records.

## Running

```bash
bash staging/suitesparse_vanheukelum_cage_dna_electrophoresis_markov_transition_values_f64/download.sh
bash staging/suitesparse_vanheukelum_cage_dna_electrophoresis_markov_transition_values_f64/build.sh
bash staging/suitesparse_vanheukelum_cage_dna_electrophoresis_markov_transition_values_f64/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/suitesparse_vanheukelum_cage_dna_electrophoresis_markov_transition_values_f64/`.
