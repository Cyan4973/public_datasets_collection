# GPN-MSA hg38 variant-effect scores, 208 gene loci, int16 centi-units

This recipe collects **GPN-MSA variant-effect scores** for every possible
single-nucleotide variant inside 208 human gene spans. GPN-MSA (Benegas et
al., *Nature Biotechnology* 2025, [paper](https://www.nature.com/articles/s41587-024-02511-w),
[code](https://github.com/songlab-cal/gpn)) is a DNA language model conditioned
on the 100-way vertebrate multiz alignment. Its score is the log-likelihood
ratio of the alternate vs the reference nucleotide at a hg38 position;
negative means the alternate allele is disfavoured (predicted deleterious).
The authors publish it for all ~9 billion possible SNVs as one tabix-indexed
BGZF TSV (`chrom pos ref alt score`, the score as text with exactly two
decimals).

One sample is one **gene locus**: every scored SNV row between the
transcription start and end of one UCSC hg38 refGene gene (1-based
`txStart+1 .. txEnd`, the tabix `pos` convention). That is the query unit the
dataset card documents ("Query a specific region (e.g. BRCA1)"). Values keep
the file order: position-major, then the three non-reference alleles in
A/C/G/T order. Each score is stored as an exact **int16 centi-unit**: the
decimal digits without the point, so `-1.68` becomes `-168`. No float rounding
is involved.

## Source and license

- Hugging Face dataset `songlab/gpn-msa-hg38-scores`, pinned to repo commit
  `cf1718a926db35d078bcb08b9dcebc803494bf37` (lastModified 2025-01-02):
  - `scores.tsv.bgz`: 37,274,961,495 B, LFS sha256 `8ecfbc05…41b4ef`. This
    file is never fetched whole: one HTTP range is fetched per gene.
  - `scores.tsv.bgz.tbi`: 2,782,844 B, sha256 `6b5241c2…deb445` (the LFS
    oid).
  - `README.md`: 2,318 B, sha256 `620b2be5…19a4`.
- License: **MIT**. The dataset card front matter at the pinned commit reads
  `license: mit`, and the HF API cardData reports `mit`. `download.sh`
  re-checks it.
- Auxiliary: UCSC `hg38/database/refGene.txt.gz` (8,668,756 B, sha256
  `58fbc18d…9756`, Last-Modified 2020-08-18). It is used only to derive and
  re-check the committed gene list; no refGene values are emitted. It is
  covered by the UCSC free-use statement in `database/README.txt` ("All the
  files and tables in this directory are freely usable for any purpose"),
  which the accepted `ucsc_hg38_*` recipes also rely on.

## Gene selection (`genes.tsv`, `discover.py`)

`discover.py` derived `genes.tsv` once from the pinned refGene and tabix
index, and the file is committed. `download.sh` and `verify.sh` re-derive it
and require an exact match. The selection rule:

1. Keep refGene transcripts on chr1–chr22, chrX and chrY only; alt, fix,
   random, chrUn and chrM contigs are dropped. The tabix names are `1`..`22`,
   `X`, `Y`, without the `chr` prefix.
2. Group transcripts by gene symbol (`name2`), which collapses duplicate
   transcripts. Drop symbols found on more than one primary chromosome (PAR
   and duplicated symbols). Also drop symbols whose transcripts do not form one
   overlapping cluster (multi-locus symbols).
3. Gene span = min `txStart` .. max `txEnd`. Keep spans of 30 kb–1.5 Mb.
   That leaves 9,581 eligible genes.
4. Sort the eligible genes by genome position and take every 48th from index
   24, skipping any pick that overlaps the previous one. Result: **208
   non-overlapping loci** on 23 chromosomes (none of the eligible chrY genes
   falls on the stride), 29.3 Mbp in total, spans from 30,240 bp to 932,610 bp
   (median 73 kb).

## Byte ranges

The range for each gene is computed from the tabix index. It collects the
chunks of all bins that overlap the region, clipped by the 16 kb linear
index. The range starts at the BGZF member that holds the smallest chunk start
(virtual offset `>> 16`). It ends 131,072 B, two maximal BGZF members, past
the member that holds the largest chunk end. Decoding starts at the record
boundary `voffset & 0xffff` of the first member. A trailing incomplete member
is ignored. The range must contain a row past the gene end, otherwise it is
rejected as incomplete. The 208 ranges total 443,234,115 B. `download.sh`
fetches them with curl (`-L` through the HF 302 to the Xet/CDN host, with
Range kept on the redirect; resumable `.part` files and stall-based retries).

## Conversion and checks

- Rows are filtered strictly to `chrom == gene chrom` and `start <= pos <= end`.
- Each score must match `-?[0-9]+\.[0-9]{2}`, i.e. exactly two decimals,
  otherwise the build fails. Value = sign × (integer part × 100 + fraction).
  It must fit int16; values that do not are fatal, never clipped.
- Every scored position must have exactly 3 rows: distinct alternate alleles,
  increasing, none equal to ref. Unscored positions are absent rows in the
  source and are not imputed.
- Output: `samples/<id>/gpn_msa_snv_score_centi_i16/<chrom>_<start>_<end>_<gene>.i16`,
  raw little-endian int16, one file per gene.
- `verify.sh` re-decodes every range independently, using zlib's gzip mode and
  a string-split parser rather than `scripts/gpn.py`. It compares bytes and
  checks the index sha256, min/max and scored positions, 3 rows per position,
  ≥1,000 values, ≥100 distinct values and a mode fraction < 0.5 per sample,
  ≥10% of values outside the int8 range, the floors and the manifest totals.
  It also re-derives `genes.tsv`.
- `scripts/gpn.py selftest` checks the BGZF/row parser on synthetic members
  (mid-line member cuts, truncated tail, incomplete range, 1-decimal score,
  int16 overflow). A real probe of the dataset card's BRCA1 example
  (17:43,044,295–43,125,364) decoded 243,210 values over 81,070 positions,
  and its first values (-160, -147, -161, -112, …) match the card's printed
  rows.

## Scope and expected output

- Realized: 208 samples (22 autosomes + X; no eligible chrY gene falls on the
  stride), 87,940,827 int16 values, 175,881,654 bytes. Per-sample values
  90,720..2,797,830 (median 219,410). At least 99.64% of positions in every
  locus are scored; 64.8% of values lie outside the int8 range; the realized
  range is -1402..1109 centi (-14.02..11.09).
- Only the score column is emitted. Positions, ref/alt bases and gene IDs are
  not output as series; the gene coordinates are in `genes.tsv` and the index.

## Caveats

- This is model-output material: a published prediction artifact, comparable
  to the accepted AlphaFold pLDDT/PAE recipes.
- The record unit is a gene locus cut from one genome-wide table, like the
  per-region phyloP samples. Genes are spaced in proportion to gene density,
  so gene-rich chromosomes contribute more samples.
- Nearest local families: phyloP/phastCons conservation tracks. Those have one
  value per base from a phylogenetic model; GPN-MSA has three allele-specific
  language-model log-likelihood ratios per base.

## Files

- `discover.py`: gene selection and range derivation (`--check` mode re-derives).
- `genes.tsv`: pinned loci and byte ranges.
- `range_sha256.tsv`: per-range sha256 pins recorded from the first download
  (2026-12-22); download.sh and verify.sh enforce them.
- `scripts/gpn.py`: TBI reader, BGZF walker, exact centi parser, self-test.
