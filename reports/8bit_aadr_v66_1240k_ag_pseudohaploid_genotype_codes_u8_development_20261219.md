# AADR v66.p1 1240K pseudo-haploid genotype codes uint8 development

## Outcome

Accepted `aadr_v66_1240k_ag_pseudohaploid_genotype_codes_u8`. Each sample is the native whole-genome genotype-call vector of one ancient individual, from the Reich Lab Allen Ancient DNA Resource (AADR) v66.p1 1240K release.

No local or downstream family stores genotype calls, the per-individual allele-count codes themselves. Here is how the nearest genomics families differ:

| Family | What it stores |
|---|---|
| `malariagen_pf7_vcf_genotype_quality_u8` | GQ Phred scores |
| `gnomad_hgdp1kg_v312_format_dp_read_depth_u8` | read depth |
| `gnomad_v41_exomes_allele_number_all_sites_u32` | population allele numbers |
| `bam_read_mapq_u8` | mapping quality |
| `ncbi_refseq_viral_genomes_u8` | nucleotides |

- Novelty kind: `new_quantity`.
- Strict v2 breadth: OK. The nearest family is `tr_train:cms__collection22._0.Tau_idAntiMu` at fdist 0.184, d_bf 0.51, c_top3 0.53. The production gap is -0.26%.

## Source and rights

- Source: Harvard Dataverse doi:10.7910/DVN/FFIDCW, version 14.0 (AADR v66.p1), RELEASED 2026-06-08.
- Files:
  - `v66.p1_1240K.aadr.patch.PUB.geno`: datafile 13994829, 7,117,276,654 bytes, md5 `5ea1d2675a271c81e55b8f8b08b3ff3b`.
  - `.ind`: 13994513, md5 `19a434ac954bcd10dbb8dba1d1188a09`.
  - `.anno`: 13994515, md5 `a2db1ac16f0f3558ed66fb251e1d5c7d`.
  - md5sum list: 13995422.
- License: CC0 1.0 (SPDX `CC0-1.0`), declared by the dataset-version API. There is no termsOfUse or termsOfAccess, and 0 of 25 files are restricted. The citation request is a scholarly norm. download.sh re-checks all of this on every run.
- Safety: only ancient and historical individuals (youngest 73 BP), published under archaeological IDs. The Human Origins file of present-day people is never requested.

## Shape and conversion

- Layout: the TGENO `.geno` has a 48-byte ASCII header (`TGENO   23089 1233013 5b63c3d2 5ccb0c38` plus NUL padding), then 23,089 records of ceil(1,233,013/4) = 308,254 bytes each.
- Header and row order: 48 + 23,089 x 308,254 equals the pinned file size. The EIGENSOFT hash of the `.ind` Genetic IDs recomputes to the header value `5b63c3d2`, so `.ind` row i is record i.
- Unpacking: each byte unpacks MSB-first as `(b>>6)&3, (b>>4)&3, (b>>2)&3, b&3`. The result is truncated to 1,233,013 codes, and the 3 padding codes must be 0.
- Code meanings: 0 and 2 = copies of the `.snp` reference allele under pseudo-haploid random-read calling; 3 = no call, kept as the native sentinel. Code 1 is fatal if it appears.
- Selection:
  - Genetic ID ends in `.AG`, Suffices is exactly `AG`, Data type is `1240k`, ASSESSMENT is `Pass`, and there are at least 460,000 autosomal 1240K hits.
  - Rows are deduplicated on the master Individual ID, which leaves 5,826 eligible individuals.
  - 400 are taken at `eligible[(2k+1)*5826//800]`.
- Per-record acceptance: missing share at most 0.70, called codes at least 0.90 x the `.anno` hits, both 0 and 2 present, and no code above 80%.
- Integrity: the whole-file md5 cannot cover range reads. Integrity rests instead on the header pin, the exact 206 length, zero padding, the alphabet and the `.anno` hit-count consistency.

## Accepted output

- Primary series: `aadr_1240k_ag_pseudohaploid_genotype_code_u8` (uint8, native_numeric).
- Samples: 400 individuals, each with 1,233,013 values.
- Primary values and bytes: 493,205,200.
- Download: 137,871,664 bytes, of which 123,301,600 are packed records.
- Code totals:
  - 0: 91,046,451
  - 2: 223,217,965
  - 3: 178,940,784
  - 1: 0
- Missing share: min 0.108, median 0.341, max 0.615.
- Coverage: 59 countries, 282 groups, dates 73 / 2,575 / 31,015 BP (min/median/max). Sex: M 210 / F 186 / U 4.
- Per-record compressibility: H0 1.40-1.49 bits/code, xz about 0.19-0.20.

## Judge checks

- `gate.py` re-run: PASS, no warnings. `verify.sh` run myself: `verify ok: 400 samples, 493205200 bytes, eligible pool 5826`.
- Independent unpack: my own stdlib MSB-first unpack of the downloaded records 0, 57, 199, 333 and 399 is byte-identical to the samples. Every `source_byte_range` starts at 48 + ind_row*308254.
- Alignment proof: over the last 20,000 codes (chrY), the 186 females are 0.97-1.00 missing (median 0.995) and the 210 males are 0.29-0.80. This confirms both the 48-byte header offset and that the `.ind` metadata matches each record.
- Statistics: I recomputed code totals and missingness over all 400 samples, and they match the builder's summary. H1 is only about 1% below H0, so the stream is close to iid within one individual but not degenerate. The fill warning does not apply (mode share 0.586).
- Near-duplicates: concordance between adjacent individuals at co-called sites is 0.69-0.81. The top values are Guam/Mariana Latte individuals from a drifted island population. No duplicates.
- Scope: I checked 59 countries and 73/2,575/31,015 BP against the `.anno` columns for Political Entity and Date mean.
- Rights: I queried the live Dataverse API: v14.0 RELEASED, CC0-1.0, no termsOfUse or termsOfAccess, 0/25 restricted. The description confirms uniform re-genotyping by sampling one random read per position, so there is one generation process.
- Novelty: the `novelty.py` terms, vocabulary and type/instrument/archive queries all come back empty for genotype calls. `--url` crashes in the tool (Invalid IPv6 URL in a corpus entry), so I grepped instead: no accepted recipe references AADR or FFIDCW. The downstream 8-bit and transformer u8 trees hold no genotype-call family.
- Width: native 2-bit codes, one per uint8, follow accepted precedent (`hf_bitnet_b158_2b4t_ternary_weights_i8`, `nasa_pds_voyager1_pws_wideband_waveform_u8`, `hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8`).
