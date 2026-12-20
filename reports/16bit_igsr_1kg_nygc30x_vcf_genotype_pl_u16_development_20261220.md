# 1000 Genomes 30x NYGC FORMAT/PL[1/1] uint16 development

## Outcome

Accepted `igsr_1kg_nygc30x_vcf_genotype_pl_u16` after one repair cycle.

The recipe collects the GATK normalized Phred-scaled **hom-alt genotype likelihood** `PL[1/1]`. That is element 2 of `FORMAT/PL` (`Number=G`, `Type=Integer`), taken from the 1000 Genomes 30x high-coverage joint call set: 3,202 samples, sequenced and jointly genotyped by NYGC on GRCh38 with GATK 3.5 HaplotypeCaller GVCF, GenotypeGVCFs and VQSR.

This is a new quantity for the corpus. The nearest local families are different fields at 8 bits:
- MalariaGEN Pf7 `FORMAT/GQ` u8;
- gnomAD HGDP+1kG `FORMAT/DP` u8;
- 1000G phase-3 BAM MAPQ u8.

Repair 1 history:
- The first build stored the interleaved PL triplets as one series.
- The judge found three unrelated distributions. `PL[0/0]` was degenerate, 96% zero. `PL[0/1]` sat in a hollow 8-bit range, max 316.
- The repair keeps only `PL[1/1]` and enlarged the windows from 2 MB to 6 MB to keep about 115 MB.

## Source and rights

- **Source:** IGSR/EMBL-EBI FTP, `data_collections/1000G_2504_high_coverage/working/20201028_3202_raw_GT_with_annot/`, the files `20201028_CCDG_14151_B01_GRM_WGS_2020-08-05_chr{1..22}.recalibrated_variants.vcf.gz` (26-143 GB each).
- **Pins:**
  - all 22 remote Content-Lengths, re-checked on every download because the files sit under `working/`;
  - 22 header ranges (bytes 0-65535) by sha256;
  - the `#CHROM` sample-order sha256 `34fdaf91…`, identical in all autosomes;
  - 44 window ranges by sha256.
- **Downloaded:** 265,537,312 bytes (44 × 6,000,000-byte windows, 22 header ranges, two READMEs).
- **License:** no SPDX text exists.
  - The IGSR disclaimer says: "Data from the 1000 Genomes Project is now available without embargo, following the final publication from the project. Use of the data should be cited in the usual way". It points users to each collection's reuse statement. The AWS Open Data registry uses the same text as the License field for 1000 Genomes.
  - The collection's reuse README is sha256-pinned at `c9171298…` and downloaded. It asks only for the Coriell/NYGC/NHGRI acknowledgement and the Byrska-Bishop et al. citation (now *Cell* 2022, doi:10.1016/j.cell.2022.08.004), with no usage restriction.
  - This is the same footing as the accepted `bam_read_mapq_u8`.
- **Safety:** donors consented to open release and there are no phenotypes. Only PL integers are emitted: no sample IDs, GT strings or alleles.

## Shape and conversion

**One sample is one complete biallelic VCF site record.** It holds `PL[1/1]` of every called sample, in VCF sample-column order, as little-endian uint16.

**Window rule.** `target = floor(L·k/3)` for k = 1, 2. The window is 6,000,000 bytes from the first validated BGZF block at or after the target. The partial leading line, the trailing cut record and the cut final block are discarded.

**Conversion steps:**
1. Look up the PL position from each record's FORMAT. Four layouts occur: `GT:AB:AD:DP:GQ:PL` 12,585, `GT:AB:AD:DP:GQ:PGT:PID:PL` 4,010, `GT:AD:DP:GQ:PL` 963, `GT:AD:DP:GQ:PGT:PID:PL` 492.
2. Parse and validate the full triplet: three non-negative integers, at most 65535, minimum 0. Any failure is fatal.
3. Emit element 2 only.

**Skips and drops:**
- No-call genotypes and `.` PL values are dropped without a sentinel: 185,119 sample fields.
- Multiallelic records are skipped: 1,312.
- Records with fewer than 1,000 called samples are skipped: 31.
- No partial-PL or constant records occurred.
- FILTER is ignored, because the field has the same meaning in PASS and VQSR-tranche records.

**Excluded components, documented:**
- `PL[0/0]`: degenerate, mode share 0.9997.
- `PL[0/1]`: max 316, a hollow 8-bit range, and redundant with `PL[1/1]` for hom-ref samples.

**Excluded chromosomes:** chrX and chrY, because male haploid PL has 2 values.

## Accepted output

- Primary samples: **18,050** (one series, `pl_homalt_u16`)
- Primary values: **57,610,981**
- Primary bytes: **115,221,962**
- Values per sample: minimum 1,102, median 3,202, maximum 3,202 (509 sites have fewer than 3,000 called samples)
- Per-window sites: 292-483, with all 22 autosomes present
- Value range 0-23,389, 5,439 distinct values
- Zero share 1.24%, share above 255 98.1%, top value 1350 at 6.2%
- Quantiles: p10 765, p50 1,182, p90 1,440, p99 1,710
- FILTER mix: PASS 17,035, VQSRTrancheINDEL99.00to100.00 548, VQSRTrancheSNP99.80to100.00 467
- Aggregate SHA-256 of the sample SHA-256s: `aa516154f2fe28a6710d64c9dd5ccb5ac540f75bee9c2f2a114dd3d60625a992`
- Strict v2: verdict OK. Nearest `tr_train:wine_small_frac` at fdist 0.3246 (d_bf 0.19, c_top3 0.25). best_bf 2.09 (top op `zl.sparse_num`), gap -2.17%. No redundant, sibling, fill or interleave flags.

## Judge checks

**Mechanics.** `gate.py` passes with 0 warnings.

**Reproducibility.**
- I ran `verify.sh` myself: exit 0 in 77 s, all 18,050 samples re-derived byte for byte by its independent gzip-member walk and parser.
- `build.sh` and `verify.sh` contain no network calls.

**Independent decode.** I decoded `chr13_k2_40822570661.bgzf` with `gzip.decompress` on BSIZE-delimited blocks. For lines 0, 7, 123, 250 and 470, the raw `PL[1/1]` of called samples equals the stored bytes.
- Raw hom-ref fields look like `0/0:.:34,0:34:99:0,99,1485`, with (PL01, PL11, DP) clustering at (81, 1215, 28-29) and (90, 1350, 31-32).
- This confirms the native GATK PL lattice. Many sites top out at 1800 (15,214 of 18,050); this is upstream, since the stored bytes equal the raw text.

**Distribution and duplicates.**
- 0 duplicate sample sha256s.
- Neighbouring sites share a median of 31% of positions (p99 90%), which is natural from shared GVCF blocks.
- 43 sites are more than 90% one value, nearly all 0. These are sites where nearly everyone is hom-alt (the reference carries the minor allele), which is natural.
- The driver's `mode_share` of 0.51 is the largest per-file modal share across 6 spaced files, not a series-level share.

**README claims.** I recomputed the quantiles, FILTER, skip and layout counts, and the aggregate sha256; all match `ingest_stats.json` and the README.

**Novelty.**
- `novelty.py --terms` found only generic "phred-scaled" families and no downstream hits.
- `--type/--instrument/--archive` returned 0 families.
- No accepted manifest uses this host or path. `novelty.py --url` crashed on an unrelated bracketed URL in the corpus, so I grepped manifests by hand.

**Rights.** I fetched the IGSR disclaimer and the AWS registry license field, and read the pinned reuse README locally. No credentials appear in any script.

**Repair 1.** All five instruction groups were applied: de-interleave, thresholds and checks, series identity, volume, and the rest kept as it was.
