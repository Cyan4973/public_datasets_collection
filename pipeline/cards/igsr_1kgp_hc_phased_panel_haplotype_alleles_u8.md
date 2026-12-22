# 1000 Genomes 30x High-Coverage Phased Panel (IGSR 20220422_3202_phased_SNV_INDEL_SV, NYGC/Byrska-Bishop et al. 2022): Per-Haplotype Phased Allele Index (GT 'a|b' unpacked to 0 = REF, 1 = ALT; 6,404 haplotypes of 3,202 samples per site in #CHROM column order) of Every Biallelic SNV/INDEL/SV Record, Site-Major, One Contiguous BGZF Window of Sites per Sample, Two Evenly Spaced Windows per Autosome (chr1-22), UInt8

- Candidate id: `igsr_1kgp_hc_phased_panel_haplotype_alleles_u8`
- Width: uint8
- Quantity: Phased allele index (0 reference, 1 alternate) per haplotype per variant site, a sparse haplotype matrix with linkage-disequilibrium structure
- Source: https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000G_2504_high_coverage/working/20220422_3202_phased_SNV_INDEL_SV/
- Resources: https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000G_2504_high_coverage/working/20220422_3202_phased_SNV_INDEL_SV/1kGP_high_coverage_Illumina.chr22.filtered.SNV_INDEL_SV_phased_panel.vcf.gz, https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000G_2504_high_coverage/working/20220422_3202_phased_SNV_INDEL_SV/1kGP_high_coverage_Illumina.chr22.filtered.SNV_INDEL_SV_phased_panel.vcf.gz.tbi, https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000G_2504_high_coverage/working/20220422_3202_phased_SNV_INDEL_SV/README_1kGP_phased_panel_110722.pdf
- License: 1000 Genomes / IGSR open data (no embargo; citation requested). This is the same basis as the accepted igsr_1kg_nygc30x_vcf_genotype_pl_u16 and bam_read_mapq_u8.
- License evidence: https://www.internationalgenome.org/IGSR_disclaimer
- License quote: Data from the 1000 Genomes Project is now available without embargo, following the final publication from the project. Use of the data should be cited in the usual way.
- Natural record: A VCF site record is the natural row: 6,404 phased alleles. Samples group contiguous site rows into one BGZF window, following the accepted malariagen_pf7 and igsr_nygc30x PL window precedent. Take a window of about 256 KB compressed (about 600-700 sites, about 4M values) at 1/3 and 2/3 of each autosome file, giving 44 samples.
- Estimated samples: 44
- Estimated primary values: 180,000,000
- Estimated download bytes: 20,000,000
- Estimated primary bytes: 180,000,000
- Decode path: curl byte ranges of the .vcf.gz. Find the first BGZF block by its magic (1f8b0804...BC), or use the .tbi offsets. Inflate the blocks with zlib (wbits -15) and drop the first partial line and the trailing partial line. For each record, take columns 10..3211 (FORMAT is 'GT' only) and emit g[0]-48 and g[2]-48 for each 'a|b'. Assert that every allele is 0/1 and the separator is '|'. Write raw uint8 site-major.
- Novelty kind: new_quantity
- Measurement type: phased_haplotype_allele_matrix
- Instrument line: Illumina NovaSeq 30x WGS, GATK joint calling plus SHAPEIT-family statistical/trio phasing (NYGC)
- Archive collection: IGSR FTP 1000G_2504_high_coverage/working/20220422_3202_phased_SNV_INDEL_SV
- Novelty evidence: novelty.py --terms phased_panel / 1kGP_high_coverage / haplotype finds no recipe using these files. The only haplotype hit is the wohns genealogy f64, a different quantity. Existing 1000G families use different files and quantities: the NYGC 20201028 joint-called VCF PL u16, the phase-3 BAM MAPQ u8, the StrictMask u8 and BAI offsets u64. AADR pseudohaploid codes (individual-major, ascertained 1240K SNPs, 0/2/3 with heavy missingness) are a different regime from this site-major sparse binary matrix. --type phased_haplotype_allele_matrix returns 0.
- Homogeneity: One file family (the same release, the same SHAPEIT-based statistical phasing, one #CHROM sample order), autosomes only (chrX v2 file excluded: haploid males), and one quantity (allele index on the 0/1 lattice). All windows have the same row width of 6,404.
- Risks: (1) Fill: about 96% zeros in the probe, so Strict v2 will raise a fill warning (advisory). The material is a genuinely sparse matrix, the classic genotype-compression target. (2) Strict v2 is unmeasured. A sparse binary stream could sit near some mostly-zero mask family, though the 6,404-periodic row structure and the LD between rows are distinctive. (3) The download is tiny relative to the output (good). Keep the total at about 180M values; do not take whole chromosomes. (4) Rights rest on the IGSR disclaimer, not a formal license, the same basis as the accepted IGSR recipes.
- Probe evidence: A 3,000,001-byte range GET (offset 200,000,000) of the chr22 phased-panel vcf.gz inflated to 102.7 MB of VCF text. It held 7,380 site records, each with FORMAT 'GT' and 3,202 samples, all phased 'a|b' with alleles in {0,1}. Counter: 0 = 45,498,495, 1 = 1,763,025 (96.3% zeros). zlib-9 ratio 53.5. Per-site ALT count quantiles: min 2, median 5, p75 36, p90 451, max 6,398. The directory listing shows chr1-22 files of 407 MB-2.5 GB with .tbi indexes, plus README_1kGP_phased_panel_110722.pdf.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_8bit/scout.20261221_155508_270074.jsonl`).
