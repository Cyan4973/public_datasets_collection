# AADR v66.p1 1240K-capture pseudo-haploid genotype codes (.AG), uint8

Native genotype codes of 400 ancient individuals from the Allen Ancient DNA
Resource (Reich Lab, Harvard Dataverse doi:10.7910/DVN/FFIDCW, version 14.0 =
AADR v66.p1, CC0-1.0). Each sample is one individual's whole-genome record of
the 1240K `.geno` (EIGENSOFT PACKEDANCESTRYMAP, transposed "TGENO" layout):
1,233,013 SNPs in `.snp` order (chr1-22, X, Y, by hg19 position), one uint8
per SNP.

| code | meaning |
|------|---------|
| 0 | read carries the alternative allele (0 copies of the `.snp` reference allele) |
| 2 | read carries the reference allele (pseudo-haploid calls are written homozygous) |
| 3 | no read at the site (missing; native in-stream sentinel, kept) |
| 1 | heterozygote; cannot occur in pseudo-haploid `.AG` data, fatal if seen |

## Source facts (probed 2026-12-19)

- Dataverse API version 14.0 (RELEASED 2026-06-08): license CC0 1.0
  (`rightsIdentifier = CC0-1.0`), no termsOfUse, no restricted files. The
  description asks for citation of the Dataverse version and Mallick et al.
  2024 (Sci Data 11:182); that is a norm, not a license condition.
- `v66.p1_1240K.aadr.patch.PUB.geno` (datafile 13994829): 7,117,276,654
  bytes = **48-byte header** + 23,089 x 308,254-byte records. The header is
  `TGENO   23089 1233013 5b63c3d2 5ccb0c38` plus 9 NULs (three spaces after
  the magic). Record i starts at `48 + i*308254`. (The candidate card assumed a
  full-record header at `(i+1)*rlen`. That is wrong: the last byte of each
  record at `48+(i+1)*rlen-1` has zero low 6 bits (padding) for all probed
  records, and the file ends exactly at `48 + 23089*rlen`.)
- The EIGENSOFT `hasharr` of the 23,089 `.ind` Genetic IDs is `5b63c3d2`, the
  same as the header, so the `.ind` row order is the record order. The `.anno`
  rows are in the same order (checked).
- `.ind`/`.anno`/md5 list sizes and md5 values are pinned. The `.geno` md5
  cannot be checked on range reads.
- `api/access/datafile/<id>` returns 303 to a presigned S3 URL, and the S3 URL
  serves 206 on Range. Every request goes through the API URL.

## Selection (one regime)

From the 23,089 rows: Genetic ID ends in `.AG`, Suffices exactly `AG`, Data
type `1240k`/`1240K` only, ASSESSMENT `Pass`, and at least 460,000 SNPs hit on
the ~1.15M autosomal 1240K targets (`.anno` col 26, about 40%). Rows are then
deduplicated on the master Individual ID, keeping the row with the most hits.
That leaves 5,826 eligible individuals, and 400 of them are taken evenly spaced
along the `.ind` order (`eligible[(2k+1)*5826//800]`). The `.ind` order follows
publication batches, so the picks span 59 countries and dates from 73 to
31,015 BP (median 2,575), with sex M 210 / F 186 / U 4.

The coverage floor keeps out near-empty records: individuals at the low end of
the `.anno` range are more than 90% code 3. Missingness in the realized picks
should fall roughly between 0.1 and 0.6. On X and Y it also depends on sex
(females have Y all-missing). This is natural variation within one calling
process.

Excluded on purpose: `.SG`/`.DG` (shotgun, diploid calls with code 1), `.TW`
(Twist panel), merged-assay rows, and the Human Origins `.HO` file
(present-day people, diploid array calls).

## Conversion

Each byte unpacks MSB-first as `(b>>6)&3, (b>>4)&3, (b>>2)&3, b&3`. The
result is truncated to 1,233,013 codes, and the 3 padding codes must be 0.
Codes are written as raw uint8 with no remapping, one file per individual:
`samples/<id>/aadr_1240k_ag_pseudohaploid_genotype_code_u8/<seq>_<GeneticID>.bin`.
Index rows also carry `genetic_id`, `master_id`, `ind_row`, `sex`,
`group_id`, `anno_hits_1240k`, `code_counts`, `missing_share`,
`source_byte_range`, `packed_sha256` and `sha256`.

## Scope and sizes

- Download: about 137.8 MB in total. That is 400 x 308,254 = 123,301,600
  bytes of records, plus the 13.4 MB `.anno`, the 1.0 MB `.ind`, the 48-byte
  header and small JSON/md5 files.
- Primary output: 400 samples x 1,233,013 = 493,205,200 bytes.
- The `.snp` file (78 MB) is not downloaded. Chromosome boundaries would only
  be auxiliary metadata, and the order is fixed by the pinned `.ind`/header
  hash and `.geno` md5.

## Checks

- `download.sh` validates the version JSON (CC0, 14.0 RELEASED, file
  ids/sizes/md5s, unrestricted), the md5 list, the `.ind`/`.anno` md5s, the
  row alignment and the `.ind` hash, and the header bytes. Each record is
  checked right after its range GET (206, exact length, zero padding, codes
  in {0,2,3}, missing share at most 0.70, called codes at least 0.90 x the
  `.anno` hits, no code above 80%). GETs are throttled to 0.5 s apart and
  retried with backoff.
- `build.sh` runs a synthetic self-test, re-runs the metadata and header
  checks, then unpacks and re-applies the record checks.
- `verify.sh` re-derives the selection, re-packs every sample with an
  independent big-integer packer and compares it byte-exact with the packed
  record, recomputes counts, missingness, degeneracy and sha256 (no
  duplicates), and checks the manifest totals.

## Novelty / risks

- No local family stores genotype calls. Nearest local genomics families are
  `malariagen_pf7_vcf_genotype_quality_u8` (GQ scores), `bam_read_mapq_u8`,
  `ena_fastq_quality_phred` and `ncbi_refseq_viral_genomes_u8` (nucleotides).
- Statistically the nearest families may be the ternary weight codes
  (`hf_bitnet_b158_2b4t_ternary_weights_i8`). The stream has 3 symbols with
  H0 of about 1.3-1.5 bits. Probe xz ratios of 0.17-0.20 sit at or slightly
  below the order-0 bound, from missingness runs and SNP clustering. The
  Strict v2 gate decides.
- Width honesty: these are native 2-bit codes in a u8 container, the same
  treatment as the accepted MXFP4/GPTQ/BitNet unpack recipes.
