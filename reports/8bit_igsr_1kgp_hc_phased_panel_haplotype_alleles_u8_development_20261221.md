# 1000 Genomes 30x phased panel haplotype alleles uint8 development

## Outcome

Accepted `igsr_1kgp_hc_phased_panel_haplotype_alleles_u8` after one repair cycle.

The recipe collects rows of the phased haplotype matrix of the 1000 Genomes Project 30x high-coverage NYGC integrated phased panel (Byrska-Bishop et al., Cell 2022). Each sample is one biallelic site record (SNV, indel or SV). It holds the allele index (0 = REF, 1 = ALT) of every one of the 6,404 haplotypes of the 3,202 samples, as raw uint8.

This family is distinct from the accepted `igsr_1kg_nygc30x_vcf_genotype_pl_u16`, which reads a different file: the unphased 20201028 raw joint call and its GATK FORMAT/PL likelihoods. It is also distinct from `aadr_v66_1240k_ag_pseudohaploid_genotype_codes_u8`, which is individual-major ancient-DNA pseudohaploid 0/2/3 codes on ascertained SNPs with heavy missingness. Novelty kind is `new_content_same_modality`, because an 8-bit genotype-call family already exists locally.

The repair cycle changed documentation only, plus one verify assertion:
- the phasing provenance was corrected;
- the upstream site filters were documented;
- the upstream splitting of multiallelic sites into biallelic rows was documented;
- `verify.sh` now asserts minor allele count >= 2.

The output stayed byte-identical.

## Source and rights

- Source: IGSR/EMBL-EBI FTP `data_collections/1000G_2504_high_coverage/working/20220422_3202_phased_SNV_INDEL_SV/`, files `1kGP_high_coverage_Illumina.chr{1..22}.filtered.SNV_INDEL_SV_phased_panel.vcf.gz` (0.43-2.51 GB each, never fetched whole). Remote sizes are pinned in `chromosomes.tsv` and re-checked on every download, because the files sit under `working/`. Each file name must be listed in `20220804_manifest.txt`.
- Pinned documents:
  - collection data-reuse README: sha256 `c9171298…`, the same pin as the accepted PL u16 recipe;
  - `README_1kGP_phased_panel_110722.pdf`: sha256 `bbc6b3fe…`;
  - `20220804_manifest.txt`;
  - `change_log.txt`.
- Upstream provenance, from the pinned panel README:
  - Site filters applied before phasing: FILTER=PASS, missingness < 5%, HWE p > 1e-10 in at least one super-population, Mendelian error <= 5%, MAC >= 2.
  - SNVs and indels were phased with SHAPEIT2-duohmm, with pedigree correction and `-W` 5 Mb. Multiallelic sites were first split with `bcftools norm`; positions were shifted for phasing and restored afterwards.
  - SVs were phased onto that scaffold with SHAPEIT4 v4.2.2 (`--scaffold --sequencing`).
- License: 1000 Genomes / IGSR open data. The IGSR disclaimer says the data are "available without embargo … cited in the usual way". The collection reuse statement asks only for the Coriell/NYGC/NHGRI acknowledgement and the Byrska-Bishop et al. citation. This is the same basis as the accepted IGSR recipes.
- Donors consented to open release. No sample IDs, phenotypes or sequences are emitted.

## Shape and conversion

- Windows: 44 windows of 262,144 bytes, two per autosome, each starting at the first BGZF block at or after `floor(L*k/3)` with k = 1, 2. Block offsets, first POS, record counts and range sha256 are pinned in `windows.tsv`.
- Decoding: complete BGZF blocks are inflated with stdlib zlib. The partial first line and the partial last line are discarded.
- Fatal checks: FORMAT must be exactly `GT`, there must be 3,202 sample columns, the separator must be `|`, and INFO AC/AN must agree with the genotypes.
- Output: each `a|b` is written as bytes `a-'0'`, `b-'0'` in `#CHROM` order (hap1, hap2 per sample), one file per site record. There is no remap and no concatenation.
- Skip guards (comma ALT, `.`, allele index >= 2, monomorphic) fire on 0 records.
- Same-position rows from the upstream multiallelic split (811 positions, 2,157 rows) are kept as natural records.
- chrX is excluded because its v2 file carries haploid male nonPAR genotypes.

## Accepted output

- Windows: 44, holding 458-854 site records each
- Primary samples: 27,454
- Primary values = bytes: 175,815,416
- Sample size: 6,404 values each (median 6,404)
- Value set: {0, 1}; share of zeros 0.95652, share of ones 0.04348
- ALT allele count: min 2 (= upstream MAC filter), median 6, max 6,402; 7,860 rows have AC = 2
- ALT-count bins: 1-9: 15,780; 10-99: 6,591; 100-999: 2,846; >= 1000: 2,237
- Symbolic SV ALT rows: 37
- Distinct payloads: 21,322 (the duplicates are perfect-LD rare variants carried by the same haplotypes, genuine)
- Download: 13,052,482 bytes
- Aggregate SHA-256 of sample SHA-256s: `712d36f6cddff3928dfa6f2eb6467b21c9e22942a4f2ac8271ef7a3ce8bd276b`
- Strict v2: OK, no redundant series, no sibling clones, no interleave warning. Fill warning justified (see Judge checks). Nearest `tr_ood:cov_col_24` at fdist 0.063, but d_bf 2.18 and c_top3 1.63. Best depth-3 ratio 126.8 (`zl.sparse_num`), production gap -2.98%.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I ran `verify.sh` successfully (9.3 s). The new assertion reports `min_minor_allele_count` 2.
- **Rebuild:** the driver's rebuild log shows the pre-repair aggregate sha `712d36f6…`, so the output is byte-identical.
- **Independent decode:** I wrote my own BGZF walker (BC-subfield BSIZE plus raw deflate), separate from both `build.sh` and `verify.sh`. On chr1_k2, chr7_k1, chr16_k2 and chr21_k1 it reproduced all 2,837 site rows byte-exactly.
- **Value scan of all 27,454 files:**
  - values are only {0,1};
  - phase is symmetric (hap1/hap2 ALT ratio 0.998);
  - per-haplotype-column ALT counts are balanced (subsample min 9, median 24, max 45);
  - per-sample zlib-9 ratio is median 142.
- **README statistics:** re-derived from the index (AC = 2 count, max AC, 811/2,157 same-position rows, 37 symbolic ALTs, min MAC 2). All match.
- **Provenance:** I decoded the pinned panel README PDF myself (stdlib zlib plus ToUnicode CMaps). The corrected phasing, filter and multiallelic-split text matches it. A grep of the recipe finds no remaining misattribution. The one leftover is a cosmetic `SHAPEIT4.2.2` comment on line 3 of `download.sh`; that file was frozen by the repair instructions, and the comment changes no behaviour.
- **Rights:** I fetched the IGSR disclaimer and read the pinned reuse README. Its sha256 matches the pin used by the accepted PL u16 recipe.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL in another recipe (a tool bug), so I ran `--terms` separately and grepped the manifests directly.
  - `--terms`, `--type`, `--instrument` and `--archive` find no prior use of this file collection or quantity. A grep of all manifests for `20220422_3202_phased`/`phased_panel` finds only this recipe.
  - `--vocabulary` shows that the 8-bit genotype-call modality already exists (AADR). Hence `new_content_same_modality`.
- **Fill warning:** justified by the source allele-frequency spectrum (upstream MAC >= 2, median AC 6). It must not be locally filtered.
