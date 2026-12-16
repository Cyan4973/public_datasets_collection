# gnomAD v4.1 exomes: per-site allele number (AN), autosomes chr8–chr22, uint32

This recipe collects the **allele number (AN)** column of the gnomAD v4.1
exomes `allele_number_all_sites` table. AN is the number of called alleles at
each genomic position across the 730,947 gnomAD v4.1 exomes (GRCh38). It is the
denominator of the allele frequency. gnomAD v4.1 computed it "across all
callable sites in the gnomAD exomes and genomes", which includes loci with no
observed variant
([v4.1 announcement](https://gnomad.broadinstitute.org/news/2024-04-gnomad-v4-1/)).
The values follow capture design and coverage. They are 0 outside the
callable region of both capture kits (Broad and UK Biobank), small at target
edges, and form plateaus up to 1,461,894 (= 2 × 730,947) with base-to-base
fluctuation on target. Edge probes show 4–68% of values above 65535 per
chromosome, so uint32 is the native fitting width, not a widening.

One sample is one whole autosome: the AN of every listed site of that
chromosome, in file (coordinate) order, as a raw little-endian `uint32` vector.
The listed sites are strictly increasing GRCh38 positions. They are the
table's callable intervals, not every base.

## Source and license

- Object: `s3://gnomad-public-us-east-1/release/4.1/tsv/exomes/gnomad.exomes.v4.1.allele_number_all_sites.tsv.bgz`
  served over anonymous HTTPS (AWS Open Data, not requester-pays). Pins:
  1,149,738,480 bytes, ETag `"cec6eec6e09f9497d8c33ba8b2280a07-69"`,
  Last-Modified 2024-04-17. The file is BGZF (concatenated gzip members) and
  has no tabix index.
- Columns: `locus AN outside_broad_capture_region outside_ukb_capture_region
  outside_broad_calling_region outside_ukb_calling_region`. Only `AN` is
  emitted. The locus and the four boolean flags are validated and then
  dropped.
- License: CC0 1.0. The gnomAD terms of use
  ([source](https://raw.githubusercontent.com/broadinstitute/gnomad-browser/main/browser/about/policies/terms.md),
  rendered at https://gnomad.broadinstitute.org/terms, retrieved 2026-12-16)
  say: *"The primary data from the gnomAD exomes and genomes are available
  free of restrictions under the Creative Commons Zero Public Domain
  Dedication. This means that you can use it for any purpose without legally
  having to give attribution."* Attribution is requested, so please
  acknowledge "gnomAD v4.1". The AWS registry entry lists "MIT; terms of use".
  The CC0 statement above is the data-specific grant. The output holds only
  cohort-level counts, with no individual genotypes or IDs. The gnomAD terms
  ask users not to attempt re-identification.

## Scope

- The scope is the 15 contiguous autosomes **chr8..chr22**, each complete:
  121,149,427 values, 484,597,708 bytes of primary output (median 8,669,833
  sites per chromosome; smallest chr21 with 2,888,577, largest chr12 with
  12,235,774).
- Realized zero fraction per chromosome is 3.2% (chr19) to 15.9% (chr21),
  6.9% overall; 56.8% of all values exceed 65535; every chromosome reaches
  the ceiling 1,461,894 and has 522k-727k distinct values.
- chr1–chr7 are left out only to keep the output well under the 1 GB cap. All
  22 autosomes would come to about 0.9 GB.
- chrX and chrY are excluded because hemizygous ploidy changes the AN scale.
- The 12 GB genomes AN table has a different cohort and scale (maximum about
  152k) and is not mixed in.

## How the chromosome ranges were found

`discover.py` documents the probing; it is not part of the pipeline. With
small HTTP range requests (about 25 MB in total), it:

1. maps the first row every 25 MB, after resyncing on the BGZF magic and
   checking the `BC`/BSIZE chain;
2. bisects each boundary down to a window under 100 KB;
3. walks the blocks to find the first row of each chromosome.

The file order is chr1..chr22, then chrX. For each chromosome N,
`chromosomes.tsv` pins the byte range
`[block before N's first-row block, end of block after N+1's first-row block)`.
It also pins the boundary loci on each side, for example
`chr7:159233527 → chr8:63941` and `chr8:145056180 → chr9:11984`. Adjacent
ranges overlap by 2–3 BGZF blocks. The total download is 626,676,407 range
bytes plus the 84-byte header block.

## Pipeline

```bash
bash staging/gnomad_v41_exomes_allele_number_all_sites_u32/download.sh
bash staging/gnomad_v41_exomes_allele_number_all_sites_u32/build.sh
bash staging/gnomad_v41_exomes_allele_number_all_sites_u32/verify.sh
```

- `download.sh` first checks the object size and ETag. It fetches the header
  block (sha256-pinned; must decode to the exact header line) and then the 15
  ranges, resumable and stall-guarded. Each range must tile exactly into
  CRC-valid BGZF blocks, and the pinned `prev_last → first` and
  `last → next_first` row transitions must appear in its edge blocks. This
  proves each chromosome is complete. Range sha256s go to
  `downloads/<id>/ranges.sha256`, and pinned sha256s are enforced once set.
- `build.sh` decodes every block with stdlib zlib, checking CRC32 and ISIZE.
  It requires each range to run previous chromosome → target → next
  chromosome. It rejects:
  - loci that are not strictly increasing;
  - non-integer, negative, odd, or larger than 1,461,894 AN values (autosomal
    AN is 2 × the number of called samples);
  - flags other than `true`/`false`;
  - first or last loci that differ from the pins.

  It writes `samples/<id>/<id>/chrN.u32`, `index/<id>/samples.jsonl`, and
  `filtered/<id>/ingest_stats.json`. The stats include the zero fraction and
  the share above 65535 for each chromosome.
- `verify.sh` re-derives every sample independently, using Python's `gzip`
  multi-member reader and a regex row parser, and compares the bytes. It
  enforces the pinned range sha256 and row count for each chromosome, and
  checks index fields and manifest totals. It rejects degenerate samples:
  under 1,000 distinct values, zero fraction ≥ 0.95, or maximum ≤ 65535. It
  also fails if fewer than 10% of all values are above 65535.

The sha256 and `rows` columns of `chromosomes.tsv` stay `-` until the first
full driver download, because they cannot be known from small probes. They
are pinned in the build phase from `ranges.sha256` and the build stats, and
`verify.sh` refuses to pass while any pin is missing.

## Known characteristics

- AN is piecewise: long zero runs between capture targets, then near-plateaus
  with small base-to-base steps on target. Edge-block probes (about 3,000–6,000
  rows each) had zero fractions of 0.5–82%. The high values come from
  telomeric and pericentromeric edges such as the start of chr18. The
  whole-chromosome zero fraction is reported per sample in the build stats and
  in `verify.latest.log`.
- All values are even, as expected for diploid autosomes. Values above 65535
  are common on target.
