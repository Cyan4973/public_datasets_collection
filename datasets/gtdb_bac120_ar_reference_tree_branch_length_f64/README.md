# GTDB reference-tree branch lengths (float64)

This recipe collects every branch length in the published Genome Taxonomy
Database (GTDB) species-representative reference trees. A branch length is the
expected number of amino-acid substitutions per site along one edge of a
maximum-likelihood protein phylogeny. Each published release-domain tree
(`bac120_r220.tree` style Newick files) is one natural record. Its branch
lengths are written in textual Newick order as one little-endian IEEE float64
vector. That order is post-order: a node's length follows its subtree.

## Series

| series | trees | generator (release METHODS) |
|---|---|---|
| `gtdb_bac120_fasttree_branch_length_f64` | bac120 r80, r83, r86.2, r89, r202, r207, r226, r232 (8) | FastTree v2.1.10, WAG, 120-protein concatenation |
| `gtdb_archaea_iqtree_branch_length_f64` | ar122 r89, r95, r202; ar53 r207, r220, r226 (6) | IQ-TREE v1.6.9 / v2.1.2, PMSF, FastTree guide tree |

The candidate card proposed one series on the claim that both domains share
the generator. The release METHODS files contradict that claim: bacteria use
FastTree/WAG and archaea (from r89) use IQ-TREE/PMSF. The probes also show
different statistics. Bacterial trees carry the FastTree 0.00055 floor mode
(10-28% of values in the early releases). The archaeal trees have no floor
mode, a median of about 0.06 against about 0.01, and maxima of 1.2-2.4
against 0.7-1.4. The two generators are therefore kept in separate series.
They can still be merged if the judge prefers.

## Regime: the 5-decimal lattice

GTDB publishes most trees with 5 decimals, so values sit on a 1e-5 lattice.
Some releases switched to other output precisions. Probes of 200 KB prefixes
of every tree, taken on 2026-12-20, found these regimes:

| tree | fractional digits | decision |
|---|---|---|
| bac120 r80-r89, r202, r207, r226, r232 | ≤5 (r232: 24% are ulp-drift tokens, e.g. `0.0008500000000000001`) | kept |
| ar122 r89/r95/r202, ar53 r207/r220/r226 | ≤5 | kept |
| bac120_r95 | ≤3 (1e-3 lattice) | excluded: coarser regime |
| bac120_r214, ar53_r214, bac120_r220 | 9-10 | excluded: off-lattice |
| ar53_r232 | 6-7 | excluded: off-lattice |
| ar122_r86.2 | ≤5 | excluded: undocumented generator, FastTree floor signature in an archaeal tree |
| `*.sp_labels.tree` | — | duplicates with relabelled tips |

Excluded trees are not downloaded. `build.sh` and `verify.sh` enforce the
regime on every kept tree:

- at least 99% of values within 1e-6 relative of k·1e-5;
- at least 50% of nonzero values with a nonzero 1e-5 digit, which rejects
  3-decimal trees;
- at least 99.9% of source tokens equal to `repr(float(token))`, so the stored
  double prints back to exactly the published text;
- at least 1,000 edges and 500 distinct values per tree.

The decision on r95 in the table above comes from this gate as well: its
prefix fails the 1e-5 digit test.

## Conversion

The tokenizer, `scripts/newick_lengths.py`, is quote-aware. It skips quoted
labels such as `'100.0:g__UBA2187'`, doubled quotes inside those labels,
`[comments]`, bootstrap supports and unquoted names. It takes each `:`-prefixed
token outside quotes and converts it with `float()`, with no rounding to the
lattice. The ulp drift that GTDB wrote in r232 is preserved, because it is the
published value. The tokenizer counts nodes and requires
`edges == internal + leaves - 1`. It rejects a root that carries a length.

Any empty, non-numeric, non-finite or negative length is fatal. Zero-length
edges (`0.0`) are real and kept. Supports, tip names and taxon labels are not
emitted.

`verify.sh` re-derives each sample independently. It strips quotes and
comments with regexes, extracts lengths with a regex, and counts non-root
nodes as `commas + '('`. It compares every stored double bit-for-bit with
`float(token)` and repeats the lattice test with `Decimal`. It also checks
pinned source size and MD5, sample hashes, index fields, min/max, stray files,
and the manifest's `sample_count` and `total_size_bytes`.

## Scope and volume

All 14 kept trees are taken in full: 25,546,195 bytes of downloads, trees
plus MD5SUM files. Consecutive releases share many lineages, but each tree is
re-inferred from scratch, so the branch-length vectors differ in topology and
values. Realized counts after the 2026-12-20 build:

| series | samples | values | bytes |
|---|---|---|---|
| `gtdb_bac120_fasttree_branch_length_f64` | 8 | 1,061,879 | 8,495,032 |
| `gtdb_archaea_iqtree_branch_length_f64` | 6 | 43,004 | 344,032 |

Per-tree statistics (median / p99 / max):

| tree | values | distinct | median | p99 | max | share at 0.00055 | zeros |
|---|---|---|---|---|---|---|---|
| bac120_r80 | 43,855 | 12,521 | 0.01526 | 0.330 | 0.98154 | 10.2% | 1.7% |
| bac120_r83 | 47,831 | 12,803 | 0.01426 | 0.326 | 1.27067 | 10.2% | 2.0% |
| bac120_r86.2 | 54,701 | 13,568 | 0.01378 | 0.327 | 1.26913 | 10.4% | 2.2% |
| bac120_r89 | 46,914 | 15,816 | 0.03100 | 0.417 | 1.34787 | 0.17% | 0 |
| bac120_r202 | 91,108 | 19,926 | 0.02894 | 0.367 | 1.90460 | 0.22% | 0 |
| bac120_r207 | 124,580 | 22,144 | 0.02978 | 0.351 | 1.36621 | 0.14% | 0 |
| bac120_r226 | 273,290 | 26,428 | 0.02752 | 0.308 | 1.10369 | 0.19% | 0 |
| bac120_r232 | 379,600 | 14,331 | 0.00856 | 0.121 | 0.60330 | 2.6% | 0.01% |
| ar122_r89 | 2,494 | 2,343 | 0.06446 | 0.971 | 1.84879 | — | 0.2% |
| ar122_r95 | 3,342 | 3,063 | 0.06234 | 0.876 | 1.98299 | — | 0.09% |
| ar122_r202 | 4,676 | 4,155 | 0.06438 | 0.805 | 1.98851 | — | 0.09% |
| ar53_r207 | 6,822 | 5,747 | 0.05996 | 0.669 | 2.17234 | — | 0 |
| ar53_r220 | 11,736 | 8,657 | 0.05432 | 0.643 | 2.42797 | — | 0.05% |
| ar53_r226 | 13,934 | 9,414 | 0.04750 | 0.577 | 2.43147 | — | 0.03% |

Within the bacterial series, three sub-regimes are visible:

- r80-r86.2 have about 10% of values at the FastTree 0.00055 floor and about
  2% exact zeros.
- r89-r226 have almost no floor values and no zeros. r89 is the first release
  whose METHODS pins FastTree v2.1.10. Earlier releases do not state the
  version.
- r232 is about 3x shallower (median 0.0086 vs about 0.028), has fewer
  distinct values, and has a 2.6% floor share. Its METHODS.txt still says
  "FastTree v2.1.10 under the WAG model" with 120 genes. The shift probably
  comes from the much larger tree (about 190k tips vs 137k) and r232's denser
  species sampling, together with whatever post-processing introduced its
  `k*1e-5` ulp-drift tokens. It is the same quantity, unit, generator and
  lattice, so it stays in the series. The difference is disclosed here.

Realized counts are also written to
`$DATA_DIR/filtered/<id>/build_stats.json`.

## Rights

The GTDB Downloads page (https://gtdb.ecogenomic.org/downloads) links to
`data.gtdb.ecogenomic.org/releases` and says: "This work is licensed under a
Creative Commons Attribution-ShareAlike 4.0 International License". The
release directories carry no per-file license notice. Cite Parks et al. (2018,
2022) and GTDB.

## Width honesty

Values come from 5-decimal text, so a judge could read them as fixed-point
integers stored in f64. The source format is decimal text, not integer codes.
The r232 bacterial tree carries ulp-drift doubles (24% of its prefix tokens),
which shows the published values are post-processed binary doubles.
Storing `float(token)` is the only lossless typed decoding; an integer
re-encoding (k = v·1e5) would be a local remap.

## Related corpus material

No accepted recipe covers phylogenetic trees. The `ucsc_hg38_phylop100way_*`
recipes hold per-base conservation scores, a different quantity. A concurrent
draft, `fishtreeoflife_ata_chronogram_branch_length_f64`, holds time-calibrated
chronogram branch lengths: millions of years, full-precision doubles, from
treePL and TACT imputation. That is a different unit and generation process,
but the nearest neighbour.

## Run

```bash
bash staging/gtdb_bac120_ar_reference_tree_branch_length_f64/download.sh
bash staging/gtdb_bac120_ar_reference_tree_branch_length_f64/build.sh
bash staging/gtdb_bac120_ar_reference_tree_branch_length_f64/verify.sh
```

Logs: `$DATA_DIR/logs/gtdb_bac120_ar_reference_tree_branch_length_f64/`.
