# MalariaGEN Pf7 VCF genotype quality (FORMAT/GQ) uint8 development

## Outcome

Accepted `malariagen_pf7_vcf_genotype_quality_u8` from the official MalariaGEN Pf7 short-variant release (Resource 34), served anonymously by the Wellcome Sanger Institute NGS server.

This is the corpus's first VCF genotype-call field. The nearest accepted 8-bit quality families hold different quantities from different processes:

- `bam_read_mapq_u8` holds per-read mapping quality.
- `ena_fastq_quality_phred` holds per-base call quality.

Each sample in this recipe is a cohort cross-section: the GATK genotype-call confidence of every one of 20,864 *P. falciparum* samples at one variant site. Byte-level breadth is OK. The nearest family is `mpc_modis_mod15a2h_fpar_u8` at feature distance 0.0846, with a compression loss of 0.23. Neither Phred family is nearest.

## Source and rights

- Source: `https://ngs.sanger.ac.uk/production/malaria/Resource/34/Pf7_vcf/Pf3D7_{01..14}_v3.pf7.vcf.gz`. These are bgzip-compressed, tabix-indexed VCFv4.2 files of 36-170 GB each, dated 2023-01-04/05.
- Pinned: the remote object size of each VCF, the sha256 of each `.tbi` (14) and of each header range (bytes 0-131071, 14), and the sha256 of the 28 window ranges.
- Column order: the sha256 of the `#CHROM` line, `1274747351fc...909c74`, is identical in all 14 nuclear VCFs.
- Download: 617,925,372 bytes (28 × 22,000,000 range bytes, plus headers, indexes and the README).
- License: CC-BY 4.0. The Data availability section of the Pf7 data note (Wellcome Open Research 8:22, PMC9971654) lists the short-variant genotypes "available both as VCF and zarr files" and states "Data are available under the terms of the Creative Commons Attribution 4.0 International license (CC-BY 4.0)".
- Community Project terms: the same section points to the Pf Community Project terms, whose URL now returns 404. MalariaGEN's current terms page states those terms "were lifted in February 2017. This dataset is now available open access". The Pf7 package page states "These data are available open access" and asks for the data-note citation.

## Shape and conversion

- **Natural record:** one VCF site line. One sample is that record's GQ for all 20,864 sample columns, in the pinned column order. Records are never concatenated.
- **Window selection:** for each nuclear chromosome, the 16 kb tabix linear-index windows at 30% and 70% of the contig length. Each is fetched as one 22 MB range starting at `voffset >> 16`. The build drops the in-block prefix before the virtual offset, the BGZF block cut by the range end, and the truncated final line.
- **Decode:** pure-stdlib BGZF/zlib. The GQ index is looked up from each record's FORMAT, which comes in two layouts: `GT:AD:DP:GQ:PGT:PID:PL:PS` and `GT:AD:DP:GQ:PL`.
- **Values:** GQ 0-99 is stored unchanged. A missing GQ is stored as the sentinel 255; all 11,694,759 occurrences are the `.` GQ subfield form. Any other token, or a value above 99, is fatal.
- **Record rule:** keep all contiguous complete records regardless of FILTER (PASS and Low_VQSLOD), SNPs and indels, with 1-6 ALT alleles. Records that are non-Core, lack GQ, or are constant are skipped and counted; none occurred.
- **Excluded:** organelle VCFs. No sample IDs, genotypes, depths or likelihoods are emitted.

## Accepted output

- Windows: 28 (2 × 14 nuclear chromosomes), with 131-245 complete records each, spanning 192-990 bp.
- Primary samples: 5,274
- Primary values: 110,036,736
- Primary bytes: 110,036,736 (uint8)
- Sample size: 20,864 values, for all samples
- FILTER: 3,639 PASS and 1,635 Low_VQSLOD
- FORMAT layouts: 3,156 `GT:AD:DP:GQ:PGT:PID:PL:PS` and 2,118 `GT:AD:DP:GQ:PL`
- Distinct values: 101 (0-99 plus 255)
- Shares: GQ=99 is 53.17%, missing (255) is 10.63%, then 3 (3.1%), 6 (2.2%), 0 (1.8%) and 9 (1.8%)
- Per-record dominant share: 0.131-0.782, median 0.548. The dominant value is 99 in 5,142 records, 255 in 82 and 0 in 50.
- Skipped records: 0
- Aggregate sha256 of the sample sha256s: `86ded5ac178ab810ec90899ea8d0b4751b60a01114e3b670c08003ac5d8e4ee1`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify run:** I ran `verify.sh` myself (1 min 49 s, success). Its independent gzip-member walk and GQ parser reproduced all 5,274 samples byte for byte. It also checked the 28 range sha256 pins, the index fields, the floors and the manifest totals.
- **Locality:** `build.sh` and `verify.sh` make no network calls. `download.sh` was last edited before the driver's 13:43 run.
- **Values:** inspected with stdlib Python over random and stride-sampled records.
  - 95.3% of valid values are multiples of 3, the GATK lattice for depth-limited homozygous calls.
  - Per-record order-0 entropy is 2.0-4.1 bits.
  - All sample sha256s are unique.
- **Correlation:** adjacent sites (about 3 bp apart) agree at 85% of positions, but only at 57% of informative positions (either value <99). 2.8% of pairs exceed 95% identity. Each record compresses on its own to about 44% (xz).
- **Inter-window variation is material:** median missing share 5.5-18%, median dominant share 0.29-0.76, PASS fraction 0.13-0.88.
- **Rights:** I read the PMC9971654 full-text XML (CC-BY 4.0 statement for the VCF genotypes), MalariaGEN's terms page (Pf Community Project terms lifted in February 2017), and the Pf7 package page ("open access"). I also confirmed that the old terms URL returns 404.
- **Novelty:** `novelty.py --url` (both resource URLs and both hosts) and `--terms`, plus `--type genotype_call_quality`, `--instrument GATK` and `--archive malariagen`, found no prior VCF, genotype-call or MalariaGEN family locally, downstream or in the registry.
- **Minor note:** the README scope text gives the window span as "roughly 0.5-1 kb". The realized range is 192-990 bp, and the record counts are stated exactly.
