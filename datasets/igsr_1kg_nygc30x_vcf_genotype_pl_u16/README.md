# 1000 Genomes 30x NYGC VCFs: per-sample hom-alt genotype likelihood (FORMAT/PL[1/1]), uint16

This recipe collects the GATK **normalized Phred-scaled hom-alt genotype
likelihood** `PL[1/1]` (element 2 of `FORMAT/PL`, `Number=G`, `Type=Integer`)
of the 1000 Genomes 30x high-coverage joint call set: 3,202 samples sequenced
and jointly genotyped by the New York Genome Center on GRCh38 (BWA-MEM, GATK
3.5 HaplotypeCaller in GVCF mode, GenotypeGVCFs, VQSR). Release:
`20201028_3202_raw_GT_with_annot`.

- **One series, `pl_homalt_u16`. One sample = one biallelic VCF site
  record**: a uint16 vector with one value per called sample, `PL[1/1]`, in
  VCF sample-column order. That is up to 3,202 values per site. Sites are
  never concatenated.
- **Values**: `PL[1/1] = round(-10*log10 P(reads | 1/1))` minus the same
  quantity for the sample's most likely genotype. It is 0 for samples called
  1/1 and grows with read depth for hom-ref samples. For GVCF hom-ref blocks
  it sits on a quantized ladder (15 x the depth band, e.g. 1215/1350/1485).
  Most values are above 255 (realized figures below).
- **No identifiers are emitted**: no sample IDs, GT strings, alleles or
  depths. Index rows carry chrom, pos, FILTER, REF length, the FORMAT layout
  and per-record drop counts.

### Why only PL[1/1], not the whole Number=G triplet

The parser reads and validates the full triplet `(0/0, 0/1, 1/1)` of every
called sample: three non-negative integers, at most 65535, minimum 0. It then
stores only element 2. A first build kept the interleaved triplets as one
series. Judge review of that build (2,000,000-byte windows, 6,071 sites) found
three unrelated distributions:

- `PL[0/0]` is 96.3% zero overall, and the median site is 99.94% zero (it is
  0 for every hom-ref sample). Strict v2 on the split stream gave mode share
  0.9997 and best_bf 145, so it is degenerate.
- `PL[0/1]` has a maximum of 316, and only 9 of 6,071 sites have any value
  above 255. That is a hollow 8-bit range inside uint16. For hom-ref
  genotypes it equals the GVCF depth band `b`, and `PL[1/1] = 15b`, so it
  largely duplicates this series.
- `PL[1/1]` is the informative 16-bit component: median about 1,190, with
  about 98% of values above 255.

So neither `PL[0/0]` nor `PL[0/1]` is emitted, as a primary or an auxiliary
series.

## Scope and window selection

The 22 autosome VCFs are 26-143 GB each (about 2 TB in total), so the recipe
never fetches one whole. It takes two windows per autosome by a byte-offset
rule:

1. `L` = the Content-Length of the VCF, pinned in `chromosomes.tsv`.
2. `target = floor(L * k / 3)` for `k = 1, 2`.
3. `block_offset` = the first BGZF block header at or after `target`. A
   header is valid when it has the magic `1f 8b 08 04`, the `BC` subfield at
   +12 and BSIZE at +16, its successor block is also valid, and the block
   inflates. `scripts/discover.py` resolved these offsets on 2026-12-20 from a
   256 KiB probe at `target`.
4. Window = bytes `[block_offset, block_offset + 6,000,000)`.

`windows.tsv` pins `target_offset`, `block_offset`, the range length and the
POS of the first complete record. `download.sh` re-checks every remote
Content-Length, because the files sit under a `working/` directory and a
changed size aborts the run. It also re-checks the `floor(L*k/3)` rule for
each pinned offset, that every range starts on a BGZF header, and the first
record position. The windows grew from 2,000,000 to 6,000,000 bytes in
repair 1 (same offsets). All 44 range sha256s are pinned in `windows.tsv`
(from the 2026-12-20 download), and download.sh, build.sh and verify.sh
reject any mismatch. download.sh resumes a shorter range left
by an earlier run, because it has the same start offset.

The decoder always discards the text before the first newline (the tail of a
record that began before the range) and after the last newline (the record cut
by the range end), plus the BGZF block cut by the range end.

chrX and chrY are excluded: male non-PAR calls are haploid, with 2 PL values
instead of 3. The 1/3 and 2/3 offsets keep the windows away from file starts,
which on acrocentric chromosomes such as chr21 hold sparse, low-call-rate
regions.

**Record rule:**

- Keep every complete record whose ALT has no comma (biallelic, so G = 3) and
  whose FORMAT starts with `GT` and contains `PL`. FILTER is ignored: PASS and
  `VQSRTranche*` records are both kept, SNPs and indels alike, because PL has
  the same meaning in all of them.
- Look up the PL position from each record's FORMAT, because it varies
  (`GT:AB:AD:DP:GQ:PL`, `GT:AD:DP:GQ:PGT:PID:PL`, ...).
- Per sample, drop the genotype when GT is a no-call (`./.`, `.|.`, `.`) or
  when PL is `.` or absent.
- Skip and count the whole record in `filtered/<id>/ingest_stats.json` when:
  - it is multiallelic (4% and 14% of records in the two dry-run windows,
    34% in one scout probe on chr22);
  - a called sample has a partially missing PL (e.g. `0,.,104`) or a PL that
    is not a triplet;
  - fewer than 1,000 values were kept (fewer than 1,000 called samples);
  - the PL[1/1] vector is constant.
- Non-integer tokens, values above 65535 and unnormalized triplets (no zero
  element) are fatal.

## Realized output

Built 2026-12-20 from the 6,000,000-byte windows:

- **18,050 site samples, 57,610,981 uint16 values, 115,221,962 bytes**
  (manifest `sample_count`/`total_size_bytes`). Per-window site counts
  range from 292 to 483 across the 44 windows.
- Values per site: median 3,202 (16,909 sites have every sample called),
  minimum 1,102. 509 sites have fewer than 3,000 called samples.
- Value distribution: max 23,389, 5,439 distinct values, zero share 1.24%,
  98.1% above 255. Quantiles: p10 765, p50 1,182, p90 1,440, p99 1,710.
  The most common value is 1350 (6.2%), then 1215 (5.3%) and 1485 (4.7%),
  which is the GVCF depth-band ladder (15 x band).
- Records: FILTER PASS 17,035, VQSRTrancheINDEL99.00to100.00 548,
  VQSRTrancheSNP99.80to100.00 467. Skipped: 1,312 multiallelic and 31 with
  fewer than 1,000 called samples. 185,119 sample fields with a '.' PL were
  dropped; no partial-PL record was seen.
- FORMAT layouts: GT:AB:AD:DP:GQ:PL 12,585, GT:AB:AD:DP:GQ:PGT:PID:PL 4,010,
  GT:AD:DP:GQ:PL 963, GT:AD:DP:GQ:PGT:PID:PL 492.
- Download: 265,537,312 bytes under `downloads/<id>/` (44 x 6,000,000-byte
  window ranges, 22 x 65,536-byte header ranges, two READMEs).

## Rights

There is no formal license text. The basis is the same as the accepted
`bam_read_mapq_u8` 1000 Genomes recipe.

- The IGSR disclaimer (https://www.internationalgenome.org/IGSR_disclaimer)
  says: "Data from the 1000 Genomes Project is now available without embargo,
  following the final publication from the project. Use of the data should be
  cited in the usual way". It also asks users to check each collection's data
  reuse statement.
- This collection's reuse statement
  (`20200526_1000G_2504plus698_high_cov_data_reuse_README.txt`) is
  sha256-pinned and downloaded. It asks only for the Coriell/NYGC/NHGRI
  acknowledgement and a citation of Byrska-Bishop et al. That paper is now
  *Cell* 2022, 185(18):3426-3440, doi:10.1016/j.cell.2022.08.004.
- The 1000 Genomes donors consented to open release. No phenotypes exist, and
  only PL integers are emitted.

## Running

```bash
bash staging/igsr_1kg_nygc30x_vcf_genotype_pl_u16/download.sh
bash staging/igsr_1kg_nygc30x_vcf_genotype_pl_u16/build.sh
bash staging/igsr_1kg_nygc30x_vcf_genotype_pl_u16/verify.sh
```

- `download.sh` uses curl only:
  - Ranges are appended to `.part` files and resumed with fresh ranged
    requests.
  - Limits are stall-based (`--speed-limit 1024 --speed-time 120`), never
    `--max-time`.
  - `--max-filesize` rejects a server that ignores `Range`.
  - It runs the parser self-test first.
- `build.sh` decodes with `scripts/nygc_pl.py`, which is pure stdlib. Its
  self-test runs synthetic BGZF through it and covers:
  - resync after junk bytes, blocks cut mid-line, and a partial trailing
    block;
  - multiallelic, partial-PL and constant-record skips, and no-call drops;
  - the 65535 bound, and rejection of negative tokens and unnormalized
    triplets.
- `verify.sh` re-decodes every range with its own gzip-member walk and
  parser, and compares every sample byte for byte. It also checks:
  - values are at most 65535, and every parsed triplet contains a 0 (checked
    during re-derivation, before element 2 is taken);
  - `value_count` equals the number of called samples;
  - index min/max match the stored uint16;
  - no record is constant, and the aggregate distribution is not degenerate:
    at least 500 distinct values, zero share at most 0.6, share above 255 at
    least 0.5, single-value share below 0.8;
  - the index and manifest totals.
- Logs are written to `.data/logs/igsr_1kg_nygc30x_vcf_genotype_pl_u16/`.
