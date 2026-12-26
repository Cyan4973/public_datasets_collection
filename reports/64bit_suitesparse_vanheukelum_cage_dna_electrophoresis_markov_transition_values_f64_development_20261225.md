# SuiteSparse vanHeukelum cage DNA-electrophoresis Markov transition probabilities float64 development

## Outcome

Accepted `suitesparse_vanheukelum_cage_dna_electrophoresis_markov_transition_values_f64`. The material is the stored entries of the vanHeukelum `cage<L>` matrices of the SuiteSparse Matrix Collection (Alexander van Heukelum, Utrecht University; ids 909-915 kept).

Each matrix is the column-stochastic transition-probability matrix of the cage model of DNA gel electrophoresis for one polymer length L: a random walk on a cubic lattice with kinks, field E = (0.1, 0.1, 0.1). The reference is van Heukelum, Barkema & Bisseling, J. Comp. Phys. 180 (2002). Each kept matrix becomes one native little-endian float64 sample.

This is the sixth SuiteSparse stored-value family, after PARSEC, TSOPF, Sandia Xyce, chemical-process and Goodwin. It is the first stochastic (Markov) matrix in the corpus and the first from this contributor. Its compression regime is distinctive: a low-cardinality alphabet (150-465 values per matrix) of full-mantissa doubles. Strict v2 measured **STRONG**: production gap −11.1%, nearest family `beijing_air_quality_uci:air_no2` at fdist 0.273, no bruteforce match.

Novelty kind: new content in a known modality (`new_content_same_modality`). The quantity, Markov transition probability, is new to the vocabulary.

## Source and rights

- **Source:** `https://sparse.tamu.edu/MM/vanHeukelum/cage<L>.tar.gz`, which 301-redirects to the collection's Cloudflare R2 bucket.
- **Pinned tarballs:** 10 (cage5..cage14), 166,630,372 bytes. Each is pinned by exact size and R2 ETag: plain MD5 for cage5..cage11, multipart `-2`/`-4`/`-15` for cage12/13/14. download.sh records the observed SHA-256 values.
- **License:** CC BY 4.0. https://sparse.tamu.edu/about says: "This website software (except for ssget) is under the MIT License. The matrices themselves are under the CC-BY 4.0 License." The same page allows modification under CC-BY 4.0 when the modifications are stated. download.sh re-checks the grant sentence.
- **Group page:** the vanHeukelum page carries only the cage-model description and the 13-matrix listing. download.sh fails if research-only, non-commercial, no-redistribution or all-rights-reserved wording appears.
- **Attribution:** the manifest carries the Davis & Hu 2011 and Kolodziej et al. 2019 citations, the contributor credit, the model reference and a CC BY modification statement.

## Shape and conversion

- **Natural record:** one matrix, i.e. the single tar member `cage<L>/cage<L>.mtx`. Banner `coordinate real general`, every nonzero stored, no explicit zeros.
- **Sample content:** the value column in Matrix Market column-major file order. Row/column indices and headers are not emitted.
- **Decoding:** `float()` to binary64. Fatal checks:
  - banner, the name/id/kind/date/author headers, the `[DNA electrophoresis, L monomers` title and the size line;
  - stored-entry count equals the pinned nnz;
  - index bounds and strict column-major order;
  - every value in (0, 1];
  - every token re-renders exactly from its double;
  - every column sums to 1 within 1e-12 (realized at most 2.0e-15).
- **Deterministic scope rules**, applied largest first and implemented independently in build and verify:
  - Rule 0 (fewer than 100 distinct values) excludes cage5 (37) and cage6 (65).
  - Rule 1 (float32-precision share ≥ 0.5) never fires; the maximum share is 0.005.
  - Rule 2 (byte-identical stream) never fires.
  - Rule 3 (value multiset ≥ 0.5 contained in a larger kept matrix) drops cage7, which is 0.755 contained in cage14.
- **Not pinned:**
  - cage3 and cage4 (19 and 49 entries);
  - cage15: 99,199,551 values = 793.6 MB of float64. Adding it would bring the total to 1.093 GB, over the cap, and a prefix would be an incomplete transition matrix.

## Accepted output

- Primary series: `cage_markov_transition_probability_values_f64` (float64, ieee754, little-endian)
- Samples: 7 (cage8..cage14)
- Primary values: 37,405,192
- Primary bytes: 299,241,536

| matrix | values | bytes | distinct | top share | min | max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| cage8 | 11,003 | 88,024 | 150 | 0.220 | 0.018757 | 0.887458 |
| cage9 | 41,594 | 332,752 | 195 | 0.228 | 0.016673 | 0.899963 |
| cage10 | 150,645 | 1,205,160 | 237 | 0.247 | 0.015006 | 0.909967 |
| cage11 | 559,722 | 4,477,776 | 297 | 0.254 | 0.013641 | 0.918152 |
| cage12 | 2,032,536 | 16,260,288 | 350 | 0.265 | 0.012505 | 0.924972 |
| cage13 | 7,479,343 | 59,834,744 | 417 | 0.272 | 0.011543 | 0.930744 |
| cage14 | 27,130,349 | 217,042,792 | 465 | 0.279 | 0.010718 | 0.935691 |

- Median sample: 559,722 values (cage11).
- Largest containment of a kept matrix in a larger one: 0.290 (cage8 in cage12); 0.174 for cage9; at most 0.0036 for the rest. Neighbouring lengths share 1-2 distinct values.
- Strict v2: best depth-3 bruteforce ratio 30.58 (`zl.tokenize_numeric_sorted`), gap −11.09%, mode share 0.275, nearest fdist 0.273. No redundant series, sibling clones, fill warnings or interleave warnings.

## Caveats

- Small population: one model at 7 lengths. The group has 13 matrices and the rules plus the cap use them all up. 7 samples matches the accepted TSOPF (7).
- Sample sizes are very uneven (cage14 holds 73% of the bytes), as in the natural records (collect, don't prepare).

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` → PASS, no warnings (values 37,405,192, bytes 299,241,536, 7 samples, median 559,722).
- **verify.sh:** I ran `bash staging/<id>/verify.sh` myself and it exited 0 (50 s). Its independent regex/Decimal decode and scope decisions match the build's, and every sample is byte-exact.
- **build.sh:** confirmed local-only (selftest, check-download, build on `.data/downloads`; no network).
- **Bytes:** I read all 7 samples with stdlib `array('d')`.
  - Every value is in (0,1]. Diagonals are near 1−1/L (0.875 = 7/8 ... 0.9286 = 13/14) and hops are 0.01-0.07.
  - Almost every distinct value uses the full mantissa (trailing-zero histogram), so float64 is not widened.
  - My own `float()` decode of cage10 and cage13 from the tarballs matches the sample files byte for byte.
- **Rights:** read the downloaded about.html (CC-BY 4.0 sentence plus the modification clause) and the group page (technical description only, no restrictive terms).
- **Novelty:** grepped datasets/staging/registry/ledger for vanHeukelum/cage (only this recipe). `novelty.py --terms` found no downstream match. `--type/--instrument/--archive` returned 0, and the vocabulary has no stochastic-matrix type. `novelty.py --url` crashed on a malformed URL in another recipe, so I checked the source paths by manual grep. The local NIST Matrix Market recipe has no cage matrices.
