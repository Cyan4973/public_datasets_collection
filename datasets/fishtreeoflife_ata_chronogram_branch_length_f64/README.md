# Fish Tree of Life ATA Chronogram Branch Lengths (float64)

Per-edge branch lengths, in millions of years (Myr), of the 100
all-taxon-assembled (ATA) time-calibrated chronograms of ray-finned fishes
(Actinopterygii, 31,516 species) published by the Fish Tree of Life project
(Rabosky et al. 2018, *Nature*; enhanced ATA release described at
<https://fishtreeoflife.org/rabosky-et-al-2018-update/>).

- Source: <https://fishtreeoflife.org/downloads/actinopt_full.trees.xz>
  (34,747,684 bytes, HTTP Last-Modified 2026-12-18T03:35:52Z, no published checksum)
- License: CC0 1.0. The Downloads page says "All data on this page are released
  under the CC0 1.0 Universal public domain dedication." The About page
  (#license) says the phylogenies are released under CC0 1.0 and that "the same
  terms apply to the data released here after that package, including the
  enhanced ATA trees". `download.sh` re-checks both sentences.

## Material

Each ATA tree is one member of a pseudoposterior distribution. A treePL
penalized-likelihood dated molecular backbone (11,633 species with genetic
data) was completed with TACT, which places the 19,888 species without genetic
data under taxonomic monophyly constraints and birth-death branching times.
Every tree is rooted, fully bifurcating, ultrametric and has the same tip set.
Across all 100 built trees, the root-to-tip height is 368.027045-368.027046 Myr
and the tip-height spread is at most 1e-5 Myr.

One sample is one tree: its 63,030 branch lengths (2 x 31,516 - 2; the root has
no edge in the source) as raw little-endian IEEE-754 float64, in the order the
`:length` tokens appear in the Newick string. 100 samples, 6,303,000 values,
50,424,000 bytes.

### Mixed decimal precision (inherent, not normalized)

Inside every tree the backbone edges are printed with 6 decimals (trailing
zeros trimmed, so 5 or fewer decimals also occur). TACT-created edges are
printed with Python-2 `str()` precision: 12 significant digits, giving 9-14
decimals and occasional exponent notation such as `4.42361323877e-05`. Across all 100
trees, 1,715,845 of 6,303,000 tokens (27.2%) have at most 6 decimals and 72.8%
have more (per-tree histograms are in `filtered/<id>/ingest_stats.json`). Every
published record has this mix, so it is a property of the material rather than
a mix of regimes across samples. Values are kept exactly as `float(token)`; no
rounding or re-quantization is done. Ultrametricity puts exactly equal values
on sister tips (cherries), a recurring motif.

## Scripts

- `download.sh`: fetches the two license pages and checks the CC0 text, then
  fetches the `.xz` resumably with curl. It rejects any size other than
  34,747,684 B. It checks the pinned SHA-256
  (`1dce6587bb33f341dc68f6356c447679387fe5c2785515b64a3b2be955ccdafe`, recorded
  from the first download on 2026-12-20; no upstream checksum is published) and
  stores it in `actinopt_full.trees.xz.sha256`. It then
  fully decodes the xz stream and checks for exactly 100 `;`-terminated trees
  with 63,030 `:` tokens each.
- `build.sh` -> `scripts/fishtree_build.py`: streams the file with stdlib
  `lzma` and runs a full Newick tokenizer over each tree. Every character must
  be a structural token, a tip label, or a `:` length. Only `:`-prefixed tokens
  are passed to `float()`, so tip labels are never parsed as numbers, including
  hyphenated ones such as `Erimystax_x-punctatus`. Each tree must:
  - have balanced parentheses and be fully bifurcating;
  - have no internal labels and no root edge;
  - have 31,516 unique tips, the same set in every tree;
  - have finite, non-negative lengths;
  - be ultrametric to within 1e-3 Myr.

  Outputs:
  - `samples/<id>/<id>/tree_NNN.f64`
  - `index/<id>/samples.jsonl` (with per-tree min, max, distinct count, zero
    count, height and sha256)
  - `filtered/<id>/ingest_stats.json` (with decimal-precision histograms)
- `verify.sh` -> `scripts/fishtree_verify.py`: re-derives the values on an
  independent path (byte-level regex over the whole decompressed text) and
  checks:
  - the topology counts and tip-set equality;
  - byte equality of every sample;
  - every index field;
  - no duplicate trees, at least 50% distinct values per tree, no constant
    series;
  - the manifest `sample_count` and `total_size_bytes`.

## Scope notes

- Only the 100-tree ATA distribution is used. The ~12k-tip treePL timetree (`actinopt_12k_treePL.tre.xz`)
  and the RAxML phylogram on the same page are separate products with a
  different generation process and precision lattice. They are deliberately
  not mixed in.
- TACT-imputed edges are model-generated placements of unsampled species
  rather than directly inferred from sequence data. The authors advise against
  using ATA trees for trait-evolution analyses. They remain the published
  primary product of the project and are used here only as numeric material.
- Overlap between trees: the dated backbone is shared, so about 24% of each
  tree's values also occur somewhere in tree 1. Edge order differs between
  trees, so only 2.5-3% of positions hold the same value as tree 1.
  3,752 values occur in all 100 trees, out of 3,723,118 distinct values in the
  corpus. Tree 1 alone compresses 1.32x with xz -6; tree 2 compressed after
  tree 1 adds at a marginal 1.63x. Each tree is still one natural published
  record, so no deduplication is done.
- Strict v2 on the full build (2026-12-20) gives verdict OK and no sibling
  clones. The recipe's best ratio is 1.357 (top op `zl.range_pack`, gap
  -2.5%). The nearest families are `tr_ood:H3_IpChi2` (fdist 0.226) and
  `tr_ood:H3_PZ` (fdist 0.226). Against H3_PZ, three of the four clone tests
  pass: d_bf 0.048, c_top3 0.065, and compatible gaps. Only fdist, which is
  above the 0.15 threshold, keeps it from being a clone. The compression
  behaviour is close to those HEP float64 families, but the feature
  distribution is not.
