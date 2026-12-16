# gnomAD v3.1.2 HGDP + 1KG per-sample read depth (FORMAT/DP) uint8 development

## Outcome

Accepted `gnomad_hgdp1kg_v312_format_dp_read_depth_u8` from the official gnomAD v3.1.2 HGDP + 1000 Genomes joint-call VCFs on the gnomAD public AWS Open Data bucket.

Each sample is a cross-section of one VCF site: the GATK approximate read depth (FORMAT/DP) of all 4,151 deeply sequenced (~30x) Illumina genomes, in the pinned sample-column order.

This recipe and two accepted 8-bit recipes have something in common, but each holds a different quantity or shape:

- `gnomad_v21_exomes_coverage_median_depth_u8` holds the cohort per-base median coverage along the genome.
- `malariagen_pf7_vcf_genotype_quality_u8` has the same VCF per-sample record shape, but holds GQ.

Byte-level breadth is OK. The nearest family is `tr_ood:fbes_0p1mhz_u8`, at fdist 0.2438 with d_bf 0.085. The genomics neighbours are all far away:

| Neighbour | fdist |
|---|---|
| `ena_fastq_phred_u8` | 0.688 |
| Pf7 GQ | 1.054 |
| MAPQ | 1.163 |
| gnomAD v2.1 coverage | 1.180 |

## Source and rights

- **Source:** `https://gnomad-public-us-east-1.s3.amazonaws.com/release/3.1.2/vcf/genomes/gnomad.genomes.v3.1.2.hgdp_tgp.chr{1..22}.vcf.bgz` and their `.tbi` files. These are anonymous objects of 9-295 GB each, served with `Accept-Ranges`.
- **Pins in `chromosomes.tsv`:**
  - remote object size and S3 ETag per autosome;
  - sha256 of each `.tbi` (22);
  - sha256 of each header range `bytes=0-131071` (22).
- **Column-order pin:** the `#CHROM` line, 4,151 samples, sha256 `1bd2f4cb…3a5168`, identical in all 22 autosomes. The FORMAT/DP header definition is also pinned.
- **Pins in `windows.tsv`:** chrom, tabix window, virtual offset, compressed and in-block offsets, range length, first-record POS and sha256 for every one of the 20,664 site ranges.
- **Download:** 2,037,237,990 pinned bytes:
  - 20,664 × 98,304 site-range bytes = 2,031,353,856;
  - 3,000,550 bytes of `.tbi` files;
  - 2,883,584 bytes of header ranges.
- **License:** CC0 1.0. The gnomAD terms page (sha256 `d04bcf05…27ec`, pinned in the manifest) states: "The primary data from the gnomAD exomes and genomes are available free of restrictions under the Creative Commons Zero Public Domain Dedication". The gnomAD v3.1.2 release news names the HGDP + 1KG subset VCFs as part of that genomes release.
- **Usage conditions:** attribution is requested, and users must not attempt to reidentify participants. Both are recorded in `usage_notes`.
- **Privacy:** the cohorts are the openly consented 1000 Genomes and HGDP samples. No sample IDs, genotypes, allele depths or likelihoods are emitted.

## Shape and conversion

- **Natural record:** one VCF site line. One sample is that record's DP for all 4,151 sample columns, one uint8 each. Records are never concatenated.
- **Site selection:**
  - Every 8th 16 kb tabix linear-index entry per autosome (131,072 bp stride). Entries with a zero or repeated virtual offset are dropped.
  - One 98,304-byte range is fetched from `voffset >> 16`.
  - Only the first complete record at the in-block offset is used; that offset must be a line start.
  - This mechanical rule (`scripts/plan_sites.py`) is re-derived from the `.tbi` by `download.sh`.
- **Why spaced sites:** an earlier contiguous-window design produced near-copies, because hom-ref DP is inherited from gVCF reference blocks (median adjacent identity 0.996). Spacing the sites removes this.
- **Decode:** pure-stdlib BGZF. BSIZE is parsed and each block is inflated as raw deflate with CRC32/ISIZE checked. The DP index is looked up in each record's FORMAT; every emitted record uses `GT:GQ:DP:AD:MIN_DP:PGT:PID:PL:SB`.
- **Values:**
  - DP 0-254 is stored unchanged.
  - A missing DP (`./.`, `.` or an empty subfield) is stored as 255.
  - DP ≥ 255 is saturated to 254 and counted.
  - Any other token is fatal.
- **Skip rules (counted):**
  - first record outside its 16 kb window;
  - first record incomplete in the range;
  - constant record;
  - more than 50% of values missing;
  - more than 1% of values saturated.
- **FILTER:** not used; DP has the same meaning in every record.
- **Excluded:** chrX and chrY (variable ploidy). No auxiliary series.

## Accepted output

- Planned ranges: 20,664
- Skipped ranges: 380 in total:
  - 305 with more than 50% missing;
  - 71 with the first record outside its window;
  - 3 with more than 1% saturated (chr5:21,495,818, chr10:42,074,115, chr20:31,064,065);
  - 1 whose first record was incomplete (chr16:46,399,618).
- Primary samples: 20,284, from 265 on chr21 to 1,800 on chr2
- Primary values: 84,198,884
- Primary bytes: 84,198,884 (uint8)
- Sample size: 4,151 values, for all samples
- Median valid DP: 32
- Missing (255): 0.729% of values
- Saturated to 254: 110 values (0.00013%)
- Distinct values: 256
- Top value share: 0.112
- Per-record dominant share: median 0.136, max 0.499
- Per-record missing share: median 0, p90 0.0026, p99 0.226, max 0.499
- FILTER: PASS 19,033, AS_VQSR 608, AC0 379, AC0;AS_VQSR 255, AS_VQSR;InbreedingCoeff 5, InbreedingCoeff 4
- Alleles: all records bi-allelic; 928 have REF length > 1
- Site spacing on a chromosome: min 115,116 bp, median 131,072 bp
- Aggregate sha256 of the sample sha256s: `8d8a622a6eeaae53622e59aae1a864f2eb2f75b4df7a31ba41907b353b79225f`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify run:** I ran `verify.sh` myself from `/tmp/autocollect/<id>/` (66 s, success). Its independent gzip-member walk and DP parser reproduced all 20,284 samples byte for byte. It also checked:
  - all 20,664 range sha256 pins;
  - the skip counts against `ingest_stats.json`;
  - that all sample sha256s are unique, and the adjacent-identity limit;
  - the aggregate checks and the manifest totals.
- **Locality:**
  - `build.sh` and `verify.sh` make no network calls.
  - `download.sh` (last edited 06:18) is the script the driver ran at 14:45-14:49.
  - That run left 20,656 pending pin cells (10,328 new rows × 2).
  - `windows.tsv` is now byte-identical to `sites.observed.tsv`, with no pending pins.
- **Values:** inspected with stdlib Python over 10 random records and a 3,000-record subset.
  - Per-record median DP is 30-34, p5/p95 about 24/40.
  - Per-individual mean DP is 26.1 / 31.5 / 45.6 at the 1st percentile, median and 99th percentile. Individuals keep stable depth offsets across sites, which is genuine per-individual coverage structure.
  - The tails are sparse: values above 100 make up 0.004% of the subset.
- **Independence:**
  - Identical-byte fraction between adjacent emitted sites: median 0.104, p90 0.144.
  - For random pairs from different chromosomes it is median 0.095, p90 0.129.
  - Concatenating 200 consecutive chr1 records compresses worse with zlib (0.594) than single records do (0.563), so the records do not copy each other.
- **Rights:** I fetched `terms.md` myself: its sha256 matches the pin, and it contains the CC0 grant for gnomAD genomes primary data and the no-reidentification clause. The v3.1.2 release news confirms that the HGDP + 1KG subset VCFs belong to that release.
- **Novelty and breadth:**
  - `novelty.py --terms` found no downstream read-depth family.
  - `--type` and `--instrument` found 0 matches. `--archive` found only `gnomad_v21_exomes_coverage_median_depth_u8`.
  - `novelty.py --url` crashes on another recipe's malformed URL (a tool bug, not this recipe). A manual grep of `datasets/` manifests found gnomAD-host recipes only for different files: the v2.1 exome coverage TSV and the v4.1 exome AN table.
  - I recomputed the Strict v2 fdist from the library and reproduced the nearest distance of 0.2438. Neither genomics neighbour is close (see Outcome).
  - Labelled `new_content_same_modality`, not `new_quantity`: read depth already exists at u8 as a cohort median, and the VCF per-sample record shape exists via Pf7 GQ.
- **Minor notes:**
  - The candidate card's title still says "Contiguous Windows". The manifest and README describe the realized spaced-site design correctly.
  - The extraction ratio is about 4% (84 MB from 2.04 GB). That is tolerable: the absolute kept signal is large, and a DP-only projection would need Hail tooling.
