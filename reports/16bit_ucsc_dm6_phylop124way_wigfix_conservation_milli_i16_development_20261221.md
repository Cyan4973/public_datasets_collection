# UCSC dm6 phyloP124way wigFix milli-unit int16 development

## Outcome

Accepted `ucsc_dm6_phylop124way_wigfix_conservation_milli_i16`, the first
evolutionary-conservation family at 16 bits. It holds per-base PHAST phyloP
scores from the UCSC multiz124way alignment of 123 insect genomes to
*D. melanogaster* dm6. The values come from the published 3-decimal wigFix
text and are stored as the exact milli-unit integers that text denotes.

This family is related to the accepted
`ucsc_hg38_phylop100way_wib_conservation_codes_u8` but distinct from it.
That recipe keeps UCSC's lossy 7-bit per-block-scaled `.wib` codes for a
human 100-vertebrate alignment. This recipe keeps the exact published values
for a different genome, alignment and source file. The statistic is the
same (signed -log10 p-value, clipped at ±20), so the novelty is new content
in a known modality, not a new modality.

## Source and rights

- Source: `hgdownload.soe.ucsc.edu/goldenPath/dm6/phyloP124way/dm6.124way.phyloP/<chrom>.phyloP124way.wigFix.gz`
  for chr2L, chr2R, chr3L, chr3R, chr4, chrX and chrY, all dated 2018-12-21.
- Compressed bytes: 266,425,994. Each file is pinned by size and by the MD5
  in the directory's `md5sum.txt`, whose SHA-256 is pinned
  (`6f4a72f0…7346e06`). The download logs a SHA-256 for every file.
- Rights:
  - `phyloP124way/README.txt`: "All the files in this directory are freely
    available for public use."
  - `genome.ucsc.edu/conditions.html`: the data are "freely available for
    any use".
  - `credits.html`: the D. melanogaster section gives acknowledgments only
    (BDGP, DHGP, FlyBase).
  - This is the same basis as the accepted hg38 phyloP and phastCons
    recipes. There is no SPDX identifier.

## Shape and conversion

- Natural record: one wigFix `fixedStep chrom=<c> start=N step=1` section,
  i.e. a contiguous aligned stretch. Sections under 1,000 bases are dropped
  and counted.
- Each value line must match `^-?(0|[1-9][0-9]*)\.[0-9]{3}$` and is converted
  as `sign*(int*1000+frac)` by integer arithmetic, then written as int16
  little-endian.
  - Values outside ±20000, malformed headers, step or span other than 1,
    other chromosomes, and overlapping or empty sections are all fatal.
  - `-0.000` maps to 0 (30,501 tokens, counted).
- chrM, chrUn_* and *_random scaffolds are excluded.
- Caveat: 129 sections begin exactly where the previous one ends, at UCSC's
  1-Mb compute-chunk starts (`x000012`). They are kept as separate samples
  at the source header, never concatenated. The hg38 precedent merged such
  abutting rows; the effect on the material is negligible.

## Accepted output

- Samples: 3,706 (chr2L 457, chr2R 858, chr3L 768, chr3R 666, chr4 68,
  chrX 519, chrY 370)
- Primary values: 121,153,104
- Primary bytes: 242,306,208
- Sample length: minimum 1,001, median 4,969.5, maximum 875,265
- wigFix bases on the 7 chromosomes: 121,966,505
- Short sections dropped: 1,948, holding 813,401 bases (0.67%)
- Values: 25,329 distinct; range -20000 to 20000; median 737; 24.4%
  negative
- Shares: mode +20000 (clip) 2.32%, -20000 5.5e-7, exact 0 0.63%
- Strict v2: OK. best_bf 1.27, top op `zl.sparse_num`, gap -0.31%. Nearest
  family `tr_train:fsdd_pcm16_1d_var` at fdist 0.18, not a clone.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** the judge's own run of `verify.sh` returned VERIFY OK (29 s).
  - It decodes with raw zlib and round(float*1000) plus an exact-text round
    trip, sharing no code with the builder.
  - It compares all 3,706 samples byte for byte and checks the index,
    sample order, stray files and manifest totals.
- **build.sh:** it only re-checks the size and MD5 of local downloads, then
  parses them. It makes no network calls.
- **Independent Decimal re-parse:** `Decimal(text)*1000` on 8 samples
  (4 chr4, 4 chrY, including the largest of each) matched the stored bytes
  exactly.
- **Value distribution:**
  - The distribution and plateau values fit phyloP.
  - 80% of values have |v|>255, so the 16-bit width is honest.
  - Per-sample lag-1 autocorrelation is 0.0–0.45.
  - No sample has more than 30% clip.
  - Samples with fewer than 50 distinct values hold 0.18% of values.
- **Duplicates:** 4 byte-identical groups (11 samples, 18,073 values,
  0.015%) are genuine upstream tandem-repeat arrays in heterochromatin near
  chrX 23.1 Mb, chr2L 23.25 Mb and chr3L 27.3–27.7 Mb. They are not
  builder artifacts.
- **Rights:** the judge read the downloaded README.txt and conditions.html
  and fetched credits.html. The scripts contain no credentials.
- **Novelty:** checked with `novelty.py` (URL, terms, `--type`,
  `--instrument`, `--archive`, `--vocabulary`, `--list-width 16`).
  - Conservation scores exist only as hg38 u8 WIB codes and Ensembl GERP
    f32. Nothing matches downstream.
  - The staging sibling `ucsc_dm6_phastcons124way_wigfix_posterior_milli_u16`
    is a different quantity and is judged separately.
  - Tool issue: `novelty.py` crashed on some URL already in the corpus
    (`ValueError: Invalid IPv6 URL`). The judge ran a `/tmp` copy that skips
    URLs it cannot parse.
