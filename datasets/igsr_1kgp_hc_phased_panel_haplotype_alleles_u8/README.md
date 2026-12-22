# 1000 Genomes 30x phased panel: per-haplotype phased allele index (uint8)

Rows of the phased haplotype matrix of the 1000 Genomes Project 30x
high-coverage NYGC phased panel (Byrska-Bishop et al., Cell 2022; IGSR
`working/20220422_3202_phased_SNV_INDEL_SV`). One sample = one biallelic
site record (SNV, indel or SV): the allele index (0 = REF, 1 = ALT) carried
by each of the 6,404 haplotypes of the 3,202 samples, as raw uint8.

## Upstream provenance (from the pinned `README_1kGP_phased_panel_110722.pdf`)

- Site filters, applied by NYGC before phasing to all variant types:
  FILTER=PASS; genotype missingness < 5%; HWE p > 1e-10 in at least one of
  the 5 super-populations; Mendelian error rate <= 5%; minor allele count
  (MAC) >= 2.
- Phasing:
  - SNVs and indels (all but 37 of the emitted rows) were phased with
    SHAPEIT2-duohmm statistical phasing with pedigree-based correction
    (per chromosome, `-W` 5 Mb).
  - SHAPEIT2 cannot phase multiallelic sites, so upstream first split them
    into separate biallelic rows with `bcftools norm`. It shifted the
    positions of the 2nd/3rd ALT rows for SHAPEIT2 and shifted them back
    after phasing.
  - SVs were then phased on top of the SNV/indel haplotype scaffold with
    SHAPEIT4 v4.2.2 (`--scaffold --sequencing`). The `##source=shapeit4.2.2`
    VCF header line reflects this final SV step. This recipe checks that line
    only to confirm the file's identity; it does not describe how the
    SNV/indel rows were phased.

## Scope

- Source files: `1kGP_high_coverage_Illumina.chr{1..22}.filtered.SNV_INDEL_SV_phased_panel.vcf.gz`
  (0.4-2.5 GB each, never fetched whole). chrX (`.v2` file) is excluded: its
  male nonPAR genotypes are haploid (see `change_log.txt`), a different row
  shape.
- 44 windows, two per autosome: 262,144 bytes of the bgzip file from the first
  BGZF block at or after `floor(L*k/3)`, k = 1, 2 (L = file size). This is the
  same rule as the accepted `igsr_1kg_nygc30x_vcf_genotype_pl_u16` recipe.
  `scripts/discover.py` resolved the offsets on 2026-12-21. `windows.tsv` pins
  the block offset, first POS, record counts and range sha256 of each window.
- Realized: 27,454 site records (458-854 per window), 175,815,416 values /
  bytes. Download is about 13.0 MB: 44 x 256 KiB windows, 22 x 64 KiB header
  ranges and four small documents.

## Sample layout

`samples/<id>/haplotype_allele_u8/<chrom>_k<k>_l<line>_pos<POS>.u8` holds
6,404 bytes. Byte `2i` is the allele left of `|` for sample column `i`, and
byte `2i+1` is the allele right of it. Column order is the VCF `#CHROM`
order, pinned by sha256. It is identical in all 22 files and in the NYGC
20201028 joint-called VCFs. The two haplotypes of a sample are the same
quantity on the same lattice, so they stay in their native haplotype-matrix
order. Splitting them into hap1/hap2 series would create statistically
identical sibling clones. Files of one window are consecutive sites, in
`range_line` order. Each index row carries `chrom`, `pos`, `window_k`,
`range_line`, `ref_len`, `alt_len`, `alt_symbolic` and `alt_allele_count`
(auxiliary bookkeeping only).
Per-window position spans, record counts and skip counts are in
`filtered/<id>/ingest_stats.json`.

## Expected statistics (not defects)

- **Fill: about 95.7% zeros.** Most sites are rare variants (median ALT count
  6 of 6,404). This is the true sparsity of a population haplotype matrix,
  the classic genotype-compression target. No local frequency filtering is
  applied to reduce it; the upstream panel already excludes sites with
  MAC < 2. The Strict v2 fill warning is therefore expected.
- Minor allele count: the realized minimum is 2, matching the upstream
  filter, and verify.sh asserts it for every sample. 7,860 rows have AC = 2,
  and the maximum AC is 6,402.
- **Same-position rows:** upstream split multiallelic sites into separate
  biallelic rows, so 811 (chrom, pos) positions carry two or more emitted
  rows (2,157 rows in total). Each is a genuine record and is kept.
- **About 22% of site rows are byte-identical to another row**: rare variants
  in perfect linkage disequilibrium, carried by exactly the same haplotypes.
  They are genuine records and are kept. verify.sh only rejects a
  distinct-payload share below 0.6.
- ALT-count bins at build: 1-9: 15,780; 10-99: 6,591; 100-999: 2,846;
  >= 1000: 2,237. 37 records have a symbolic SV ALT. These are the SV rows
  phased in the SHAPEIT4 scaffold step.

## Validation

- `download.sh` checks every pinned remote Content-Length (the files are in a
  `working/` directory) and that each file name is listed in the release md5
  manifest. It checks the sha256 of every header range and window, the
  `#CHROM` order, the `##source=shapeit4.2.2` line (a file-identity check)
  and the FORMAT/GT definition. It
  then parses every record of every window.
- Record policy (build and verify):
  - Fatal: FORMAT other than exactly `GT`; not exactly 3,202 sample columns;
    an unphased `/`, haploid or malformed GT; INFO `AC` not equal to the
    number of ALT alleles, or `AN` not 6,404.
  - Skipped and counted, as guards only: a comma-separated ALT, any `.`
    allele, any allele index >= 2, or a monomorphic row. No values are
    remapped. These guards never fire on this panel (0 realized), because
    upstream already split multiallelic sites into biallelic rows and
    removed missing genotypes.
- `verify.sh` independently re-decodes every range with its own gzip-member
  walk and per-token parser and compares the bytes. It also checks:
  - values are in {0, 1} and no sample is constant;
  - every sample has min(ALT count, 6404 - ALT count) >= 2, the upstream
    MAC >= 2 filter (the realized minimum is printed);
  - aggregate ALT share is in [0.005, 0.5];
  - the index and the manifest totals match.

## License

1000 Genomes / IGSR open data, the same basis as the accepted
`igsr_1kg_nygc30x_vcf_genotype_pl_u16` and `bam_read_mapq_u8` recipes. The
IGSR disclaimer says the data are "available without embargo" and asks for
citation. The collection's data-reuse README (sha256-pinned) asks for the
Byrska-Bishop et al. citation and the NYGC/NHGRI/Coriell acknowledgement.
There is no formal license text. The donors consented to open release, and
no identifiers or phenotypes are emitted.

## Nearest families

- `igsr_1kg_nygc30x_vcf_genotype_pl_u16`: same cohort, but a different file,
  quantity and width. It holds GATK genotype likelihoods of the unphased
  joint call. This recipe holds the filtered phased panel: SNVs and indels
  phased with SHAPEIT2-duohmm plus pedigree correction, and SVs phased with
  the SHAPEIT4 scaffold.
- `aadr_v66_1240k_ag_pseudohaploid_genotype_codes_u8`: individual-major
  ancient-DNA pseudohaploid codes on 1240K ascertained SNPs, with heavy
  missingness. This recipe is site-major, phased, diploid and covers all
  variants.
- Mostly-zero mask families (e.g. `igsr_1kg_grch38_strict_accessibility_mask_codes_u8`):
  run-length masks along the genome. Here the 1s are scattered across
  haplotypes with LD structure between rows.

Strict v2 preview at build time (2026-12-21, `strict_v2.py gate`): verdict OK,
no redundant series, fill warning only (sampled mode share 0.9997, because
most sampled rows are rare sites). Nearest by features: `tr_ood:cov_col_24`
(fdist 0.063, but d_bf 2.18 and c_top3 1.63, so not a clone). Best depth-3
ratio 126.8 (top op `zl.sparse_num`), production gap -2.98%.
