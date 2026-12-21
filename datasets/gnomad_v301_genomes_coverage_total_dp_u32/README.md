# gnomAD v3.0.1 genomes: per-base summed read depth (total_DP), fixed window of chr1–chr22 and chrX, uint32

This recipe collects the **total_DP** column of the gnomAD v3.0.1 genome
coverage summary. total_DP is the sum, over all 71,702 gnomAD v3 genomes
(PCR-free Illumina WGS, GRCh38), of each genome's read depth at one reference
base. The summary's `mean` column is exactly `total_DP / 71,702` (checked on
every emitted row). Typical values are 1.5–2.6 million reads (about 30× per
genome). The track has base-to-base fluctuation of hundreds to tens of
thousands of reads, dips at low-mappability or GC-extreme bases and pileups in
repeats. Typical values need 21–22 bits; pileup outliers reach 27 bits (chr20 maximum 131,882,077). uint32 is the native fitting width.

One sample is one chromosome's fixed window, **GRCh38 positions
31,000,001..32,250,000** (1.25 Mb), as a raw little-endian `uint32` vector of
total_DP in coordinate order. There are 23 samples: chr1..chr22 and chrX.

## Source and license

- Object: `s3://gnomad-public-us-east-1/release/3.0.1/coverage/genomes/gnomad.genomes.r3.0.1.coverage.summary.tsv.bgz`,
  served over anonymous HTTPS (AWS Open Data, not requester-pays). Pins:
  80,942,872,512 bytes, ETag `"e1f6d6b8417662cb09bb9eb44b6e6055-9650"`,
  Last-Modified 2020-12-16. The file is BGZF (concatenated gzip members), one
  row per reference base, sorted chr1..chr22, chrX, chrY. No tabix index is
  published.
- Columns: `locus mean median_approx total_DP over_1 over_5 over_10 over_15
  over_20 over_25 over_30 over_50 over_100`. Only `total_DP` is emitted. `mean`
  is used as a cross-check. `median_approx` and the `over_N` fractions are not
  emitted: they are derived summaries of the same depth distribution.
- License: CC0 1.0. The gnomAD terms of use
  ([source](https://raw.githubusercontent.com/broadinstitute/gnomad-browser/main/browser/about/policies/terms.md),
  sha256 `d04bcf05…5e27ec`, retrieved 2026-12-20; rendered at
  https://gnomad.broadinstitute.org/terms) say: *"The primary data from the
  gnomAD exomes and genomes are available free of restrictions under the
  Creative Commons Zero Public Domain Dedication. This means that you can use
  it for any purpose without legally having to give attribution."*
  Attribution is requested. The output holds only cohort-level sums. The terms
  ask users not to attempt re-identification.

## Window rule (same on every chromosome)

Whole chromosomes are 1–8 GB of compressed text each, so each sample is a
bounded window. The rule is a fixed GRCh38 interval, **31,000,001..32,250,000**,
on every chromosome. It is not "the leading loci of each chromosome", for this
reason: on the acrocentric chromosomes (chr13, 14, 15, 21, 22) the first covered
loci are pericentromeric satellite or rDNA-adjacent sequence with extreme
pileups, which would make those samples a different regime.

Position 31 Mb is:

- past the centromere of every acrocentric chromosome, of chr17 and chr19,
  and of chr20 (centromere ends near 30.04 Mb);
- before the centromere of every other chromosome.

Every window is therefore ordinary euchromatin of one arm. Some windows still
contain segmental duplications, for example 15q13 and 16p11.2. Those are kept
as they are: they are part of the quantity.

- **chrY is excluded.** Outside the PARs only the XY genomes (roughly half the
  cohort) contribute, so its depth level is a separate, sex-dependent regime.
- **chrX is kept.** It is the same quantity at a lower plateau (XY genomes
  carry one copy).

## How the byte ranges were found

`discover.py` documents the probing; it is not part of the pipeline. It used
about 50 MB of 96 KB range probes on 2026-12-20. For each chromosome it:

1. runs an interpolation search on a linear GRCh38 coordinate for the rows
   `<chrom>:31000001` and `<chrom>:32250001`, resyncing on the BGZF magic and
   checking the `BC`/BSIZE chain at each probe;
2. walks the blocks at each target to find the block holding that row.

`windows.tsv` pins, per chromosome, the range
`[block before the block holding <chrom>:31000001, end of block after the block holding <chrom>:32250001)`.
It also pins the edge rows. All 23 windows turned out to have exact edges
(`31000000 → 31000001` and `32250000 → 32250001`). Ranges are 34–42 MB each,
817,314,365 bytes in total, plus the 27,220-byte header block. That is about
28 compressed bytes per emitted value; the other 12 columns account for the
difference.

## Pipeline

```bash
bash staging/gnomad_v301_genomes_coverage_total_dp_u32/download.sh
bash staging/gnomad_v301_genomes_coverage_total_dp_u32/build.sh
bash staging/gnomad_v301_genomes_coverage_total_dp_u32/verify.sh
```

- `download.sh` first checks the object size and ETag with a HEAD request. It
  fetches the header block (sha256-pinned; must decode to the exact header
  line followed by `chr1:10001`) and then the 23 ranges. Transfers are
  resumable `.part` accumulation with stall-based aborts and no `--max-time`.
  Each range must tile exactly into CRC-valid BGZF blocks, and the pinned
  edge-row transitions must appear in its first and last three blocks. Range
  sha256s go to `downloads/<id>/ranges.sha256`, and pinned sha256s are
  enforced once set.
- `build.sh` (`scripts/gnomad_cov.py`) decodes every block with stdlib zlib,
  checking CRC32 and ISIZE. It rejects:
  - foreign-contig rows;
  - loci that are not strictly increasing;
  - ranges that do not start before or end after the window;
  - non-integer total_DP, and values ≥ 2^32 (the upstream Hail type is int64);
  - rows where `mean × 71,702` and total_DP disagree by more than the
    5-significant-digit rounding of `mean`;
  - first or last window loci that differ from the pins.

  Gaps in position inside a window are counted and logged, and stored in the
  index (`gap_count`, `missing_positions`). They are never filled. It writes
  `samples/<id>/<id>/chrN.u32`, `index/<id>/samples.jsonl` (min and max come
  from the stored uint32 values) and `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-derives every sample independently, using Python's `gzip`
  multi-member reader and a regex row parser, and compares the bytes. It
  enforces the pinned range sha256 and row count for each window, and checks
  index fields and manifest totals. It rejects degenerate samples:
  - fewer than 500,000 values or 10,000 distinct values;
  - fewer than half of adjacent values differing;
  - median or maximum ≤ 65535;
  - zero fraction above 0.2;
  - duplicate sample content.

  It also fails if fewer than 50% of all values are above 65535.

The `sha256` and `rows` columns of `windows.tsv` were pinned in the build
phase (2026-12-20) from the first full driver download (`ranges.sha256`) and
the build stats. `verify.sh` refuses to pass if any pin is missing or differs.

## Realized output (build of 2026-12-20)

- 23 samples, 28,634,166 values, 114,536,664 bytes. The median sample has
  1,250,000 values. Zero fraction overall is 0.061%, and 99.65% of values are
  above 65535.
- Per-window medians are 2.21–2.25 million on autosomes and 1.72 million on
  chrX. On most windows the 1st–99th percentile range is about 1.4–2.5 million.
- **Position gaps** are logged, not filled. Gaps are reference positions that
  have no row in the source, typically assembly N gaps:
  - chr2: 4 single-base gaps.
  - chr4: 2 gaps, 13,294 positions; the main one is 31,819,296..31,832,569.
  - chr20: 3 gaps, 102,506 positions; two of them are 50 kb assembly gaps at
    about 31.00–31.05 and 31.11–31.16 Mb.
  - chr21: 2 gaps, 30 positions.

  Their samples are correspondingly shorter. chr20 is the shortest, at
  1,147,494 values.
- **chr20 still has a pericentromeric tail.** Its first ~140k listed bases
  (31.0–31.16 Mb, between and around the assembly gaps) hold 23,042 values
  above 5 million, with a maximum of 131,882,077 (about 1,840× per genome),
  which is satellite pileup. The 99th percentile of chr20 is 25.6 million.
  The window rule was not tuned per chromosome to cut this out. The rest of
  chr20 is ordinary euchromatin.
- Other isolated pileups: chr1 (269 values > 5M, max 11.6M), chr7 (89),
  chr16 (1,155, max 7.1M, the 16p11.2 segmental duplications), chr21 (328,
  max 17.0M).
- **chr6 zeros.** The chr6 window is inside the MHC. It has 17,305 zero values
  in 158 runs, the longest being 9,382 bases from 32,014,602. These are in the
  C4/TNXB/CYP21A2 segmental-duplication region, where the coverage pipeline
  reports no depth. They are real source values, not missing markers.
- Strict v2 gate (`tools/autocollect/strict_v2.py`) on the built output gave
  verdict STRONG: production gap −12.7%, best bruteforce 2.71 (`zl.delta_int`),
  nearest fdist 0.207 (`usgs_geomag_xyz_minute_f32`, not a clone), no
  redundant series.

## Pre-download probe notes (about 320k probe loci on chr1, chr4 and chr7)

- Medians are about 2.2–2.3 million, with minima of 300–37,000 at
  low-mappability bases and maxima of about 2.5–2.6 million. Those probe
  chunks had no zeros or gaps; the full build has some (see above).
- A Strict v2 pre-check on these probe chunks gave STRONG: production gap
  −14.1%, best brute-force ratio 2.74 (`delta_int`), nearest family fdist 0.297
  (geonames population). The gnomAD v4.1 AN family is not among the nearest.
- The emitted values are cohort aggregates that change at almost every base.
  They are not a cumulative or plateau-like curve.
