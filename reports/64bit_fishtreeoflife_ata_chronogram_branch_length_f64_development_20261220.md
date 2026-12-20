# Fish Tree of Life ATA chronogram branch-length float64 development

## Outcome

Accepted `fishtreeoflife_ata_chronogram_branch_length_f64`. It takes the 100 all-taxon-assembled (ATA) time-calibrated chronograms of ray-finned fishes published by the Fish Tree of Life project (Rabosky et al. 2018, *Nature*, enhanced ATA release). Each tree's per-edge branch lengths, in millions of years, become one native float64 sample.

This is the corpus's second phylogenetic branch-length family. It is distinct from the accepted `gtdb_bac120_ar_reference_tree_branch_length_f64`:
- GTDB holds maximum-likelihood substitution-rate phylograms (FastTree/IQ-TREE, 5-decimal lattice, substitutions per site).
- This recipe holds ultrametric time trees: a treePL penalized-likelihood dated backbone completed by TACT taxonomy-constrained birth-death imputation, in Myr.
- Strict v2 places the two far apart (fdist 0.42 and 0.62).

Novelty is therefore `new_content_same_modality`, not `new_modality` as the candidate card claimed.

## Source and rights

- Source: `https://fishtreeoflife.org/downloads/actinopt_full.trees.xz` (official project site)
- Compressed bytes: 34,747,684
- HTTP Last-Modified: 2026-12-18T03:35:52Z
- SHA-256 (trust-on-first-use, pinned; no upstream checksum is published): `1dce6587bb33f341dc68f6356c447679387fe5c2785515b64a3b2be955ccdafe`
- License: CC0 1.0. The Downloads page says "All data on this page are released under the CC0 1.0 Universal public domain dedication." The About page (#license) applies CC0 1.0 to the phylogenies and says "The same terms apply to the data released here after that package, including the enhanced ATA trees". `download.sh` re-checks both sentences on every run.

## Shape and conversion

Each natural record is one ';'-terminated Newick tree from the 100-tree TACT pseudoposterior distribution. Every tree is rooted, fully bifurcating and ultrametric, with the same 31,516 tips. A sample is the tree's 63,030 branch lengths (2 × 31,516 − 2; the root has no edge), in order of appearance.

The file is streamed with stdlib `lzma`, and a full Newick tokenizer covers every character. Only ':'-prefixed tokens go through `float()`; the values are packed as little-endian IEEE-754 binary64 with no rounding, rescaling or reordering. Any of the following is fatal: a polytomy, an internal label, a root edge, a malformed, negative or non-finite length, a tip set that differs from tree 1, or a tree that is not ultrametric within 1e-3 Myr.

Each tree mixes two print precisions:
- Backbone edges are printed with at most 6 decimals: 1,715,845 of 6,303,000 tokens (27.2%), and 27.04–27.34% in every tree.
- TACT edges are printed with about 12 significant digits.

The mix is inherent to every record and is kept as published. The 12k treePL timetree and the RAxML phylogram are separate products and are excluded.

## Accepted output

- Primary samples: 100 (`tree_001.f64` … `tree_100.f64`)
- Values per sample: 63,030
- Primary values: 6,303,000
- Primary bytes: 50,424,000
- Value range: 3.43e-7 to 320.908989 Myr; 0 zero-length edges
- Distinct values per tree: 52,282–52,442; 3,723,118 distinct across the corpus
- Root-to-tip height: 368.027044–368.027046 Myr; ultrametric spread ≤ 1.0e-5 Myr
- Aggregate sample SHA-256: `b2fcacc033aa2d0eff0e556fb583dea9e3670264a6402502435bdf2411ebb40c`
- Sorted tip-set SHA-256: `910bb7301307f2fd33e8708cd2394f9579ae3c5c4a136405505102ab494e7188`
- Strict v2: verdict OK. Best ratio 1.357 (top op `zl.range_pack`), gap −2.5%. Nearest families: `tr_ood:H3_IpChi2` (fdist 0.2257) and `tr_ood:H3_PZ` (fdist 0.2260, d_bf 0.048, c_top3 0.065). Only fdist separates it from H3_PZ.

## Caveats

- **Shared backbone.** All trees share the dated backbone: about 24% of each tree's values also occur in tree 1, but only 2.2–3.2% at the same position. With xz, tree 2 adds at a marginal 1.63x after tree 1, against 1.32x for tree 1 alone. Each tree is still one published record, so nothing is deduplicated.
- **Imputed edges.** About 73% of edges are model-imputed (TACT) placements of the 19,888 species without genetic data. The authors advise against using ATA trees for trait-evolution analyses. Here they serve only as numeric material, and they are the project's published primary product.
- **Close compression behaviour.** In compression terms the material sits close to the HEP float64 OOD families. The separation rests on the feature distance (0.226 against the 0.15 threshold).

## Judge checks

- **Gate:** reran `python3 tools/autocollect/gate.py staging/<id>`. PASS, no warnings.
- **Verify:** reran `bash staging/<id>/verify.sh`. `verify_ok`, 100 trees, 6,303,000 values, 50,424,000 bytes.
- **Archive hash:** the local archive sha256 matches the pin.
- **Build inputs:** build.sh and verify.sh read only local files; no network or credentials.
- **Bytes:** inspected trees 1, 2, 50 and 100 with `struct`:
  - ranges and quantiles are plausible for Myr edge lengths;
  - 0–3 float32-exact values per tree, so the 64-bit width is honest;
  - no zeros, no fill;
  - cherry pairs give about 10.7k consecutive equal values per tree.
- **Independent re-derivation:** wrote a separate char-scan parser over the raw decompressed tree 3; it reproduced the sample bytes exactly, including exponent-notation tokens.
- **Builder claims:** recomputed the cross-tree overlap (same-position 2.24–3.18%, 23.9–24.2% of values shared with tree 1, 3,752 values in all 100 trees), the xz marginal (1.321x / 1.626x) and the decimal histogram. All match the builder's claims within rounding.
- **Rights:** read the license text in the downloaded `downloads.html` and `about.html`, and fetched the live About page. The CC0 text explicitly covers the enhanced ATA trees, and the Downloads page links "Complete all-taxon assembled chronograms" to the exact file.
- **Novelty:** ran `novelty.py --terms`. The only match is the already-accepted GTDB recipe, via the term "newick". `--vocabulary` and `--type/--instrument/--archive` show the same measurement type, with no shared instrument line or archive. `novelty.py --url` crashed with "Invalid IPv6 URL", so the term search was relied on.
- **GTDB in the Strict v2 pool:** GTDB was adopted into the 64-bit library at 07:53:10, before this candidate's profile was cached at 07:53:55. Recomputing from the cached library vectors (1,165 entries) gives GTDB fdist 0.425 (archaea) and 0.616 (bac120), with d_bf 0.84 and 1.24. The driver's nearest neighbours and the OK verdict are confirmed.
- **Minor discrepancies (not material):**
  - README same-position range: 2.5–3% stated, 2.2–3.2% measured.
  - README lower height: 368.027045 stated, 368.027044 measured.
  - The builder summary's corpus minimum (5.4e-7) is wrong; the actual value is 3.43e-7. No recipe file states it.
