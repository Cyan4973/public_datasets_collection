# GTDB reference-tree branch-length float64 development

## Outcome

Accepted `gtdb_bac120_ar_reference_tree_branch_length_f64`. It holds the per-edge maximum-likelihood branch lengths of the published Genome Taxonomy Database (GTDB) species-representative reference trees. Each release-domain tree is one natural sample: its branch lengths in textual Newick order (post-order), as little-endian IEEE float64.

There are two primary series, split by tree-inference generator:

| series | trees | generator (release METHODS) |
|---|---|---|
| `gtdb_bac120_fasttree_branch_length_f64` | bac120 r80, r83, r86.2, r89, r202, r207, r226, r232 | FastTree (v2.1.10 from r89), WAG, 120-protein concatenation |
| `gtdb_archaea_iqtree_branch_length_f64` | ar122 r89, r95, r202; ar53 r207, r220, r226 | IQ-TREE v1.6.9 / v2.1.2, PMSF, FastTree guide tree |

No accepted recipe, registry row or downstream family holds phylogenetic branch lengths. Related corpus material is the per-base conservation scores (phyloP, phastCons, GERP) and the tsinfer genealogy node times (`wohns_unified_genealogy_node_time_f64`), which are different quantities.

## Source and rights

- Source: official GTDB release directories, https://data.gtdb.ecogenomic.org/releases/ (University of Queensland, Australian Centre for Ecogenomics).
- Files: 14 plain Newick `.tree` files, 25,504,559 bytes, plus each release's `MD5SUM`/`MD5SUM.txt`.
- Pinning: each file is pinned by exact size, MD5 (cross-checked against the release's own MD5SUM file) and SHA-256 in the manifest.
- License: CC BY-SA 4.0. The GTDB Downloads page (https://gtdb.ecogenomic.org/downloads) says "This work is licensed under a Creative Commons Attribution-ShareAlike 4.0 International License" directly above the "GTDB Data Files" table, which links to the release directories. The citations are Parks et al. 2018 and 2022.

## Shape and conversion

- Natural record: one published release-domain reference tree, such as `bac120_r226.tree`. A sample is every non-root edge length, both tip and internal edges, in Newick text order.
- Tokenizer: a pure-stdlib, quote-aware tokenizer (`scripts/newick_lengths.py`). It skips quoted GTDB taxon labels (`'100.0:g__X'`), bootstrap supports, unquoted names and `[comments]`, rejects a length on the root, and requires edges = internal + leaves − 1.
- Value: each length is the double from `float(token)`, stored unchanged with no lattice snapping.
- Regime gate, applied per tree in both build and verify:
  - at least 99% of values on the 1e-5 lattice;
  - at least 50% of nonzero values with a nonzero fifth decimal;
  - at least 99.9% of tokens equal to `repr(float(token))`;
  - at least 1,000 edges and 500 distinct values.
- Excluded trees (not downloaded):
  - bac120_r95: 3 decimals.
  - bac120_r214, ar53_r214, bac120_r220: 9-10 decimals.
  - ar53_r232: 6-7 decimals.
  - ar122_r86.2: archaeal, but carries the FastTree 0.00055 floor signature.
  - `sp_labels` variants: duplicate trees with relabelled tips.

## Accepted output

| series | samples | values | bytes | min / median / max sample (values) |
|---|---|---|---|---|
| `gtdb_bac120_fasttree_branch_length_f64` | 8 | 1,061,879 | 8,495,032 | 43,855 / 72,904.5 / 379,600 |
| `gtdb_archaea_iqtree_branch_length_f64` | 6 | 43,004 | 344,032 | 2,494 / 5,749 / 13,934 |
| total | 14 | 1,104,883 | 8,839,064 | median 45,384.5 |

Aggregate decoded SHA-256 of the sample bytes, concatenated in index order:

- bacterial: `749a32c63da5c7bd08251877db3572c5cddc4ba10e557c5be732c4669551371c`
- archaeal: `3a5ee3442f162b3db3fa97194cedf025176cd4183970e639b453156794fcf682`
- all: `4f2effa1904778bcbcef3613f08eee038403aa5937530255edeafa1580070e68`

Strict v2 (driver):

| series | best_bf | top op | gap_pct | nearest fdist | nearest family |
|---|---|---|---|---|---|
| bacterial | 4.68 | `zl.tokenize_numeric_sorted` | 1.39 | 0.163 | cepii trade tonnes |
| archaeal | 3.14 | `zl.range_pack` | 14.35 | 0.196 | binance taker volume |

The verdict is OK. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate and verify:** I re-ran `gate.py` (PASS, no warnings) and `verify.sh` (PASS on all 14 trees). verify's regex extraction and node counting are independent of the tokenizer, and it compares every stored double with `float(token)` bit-for-bit.
- **Bytes:** I decoded every sample with `struct`. All values are finite and non-negative, between 0 and 2.43147, with exponents from 2^-13 to 2^1. Only 0.02–2% of values are float32-exact, so the 64-bit width is honest for decimal-text reals; the precedent is exomol F12.6 decoded to f64. Every tree has 100% of values on the 1e-5 lattice, apart from rare root-split edges such as 0.122835 in r80.
- **Sub-regimes in the bacterial series:**
  - r80–r86.2 have about 10% of values at 0.00055 and about 2% zeros.
  - r89–r226 have a minimum of 0.0005 and no zeros.
  - r232 has a median of 0.0086, 2.6% of values at the floor and 27.2% ulp-drift doubles.
- **r232 drift:** distinct doubles equal distinct lattice points (14,331 each), so the drift is a deterministic one-to-one mapping and adds no entropy. r232's value entropy (11.87 bits) lies within the range of the other bacterial trees (11.8–13.5 bits). I kept r232 in the series.
- **Cause of the r232 shift:** the r232 RELEASE_NOTES document that WitChi compositional-bias filtering was applied to both MSAs before tree inference. This is the documented likely cause of the shallower tree. r232's METHODS.txt is byte-identical to r226's boilerplate. The README attributes the shift to tree size and post-processing and does not mention WitChi; this report records the correct cause.
- **Near-duplication:** 4-gram overlap between consecutive releases is at most 0.6%, and that comes from floor repeats. Each release is an independent re-inference.
- **Exclusions:** I probed the excluded trees with range GETs. The decimal regimes are as stated: r95 has 3 decimals; r214 and r220 have 9; ar53_r232 has 6–7; ar122_r86.2 shows the floor signature.
- **Rights:** I fetched the Downloads page and confirmed the CC BY-SA 4.0 statement placed directly above the data-files table. No scripts contain credentials.
- **Novelty:** the repo's `novelty.py --url` crashes on an existing manifest URL ("Invalid IPv6 URL"), so I ran a `/tmp` copy patched to skip unparsable URLs. It found only this draft and the unaccepted `fishtreeoflife` chronogram draft, which is in millions of years with a different generator. `--type/--instrument/--archive` returned 0/0/0. I label this `new_quantity`, not `new_modality`, because genealogy node ages already exist in the corpus.
- **Volume:** the recipe takes the whole population of 5-decimal-lattice trees. The archaeal series is small (344 KB) but is a distinct generator regime with 6 natural samples, all that the source offers on this lattice.
