# 10x Genomics Xenium V1 transcript decoding quality (qv) float32 development

## Outcome

Accepted `tenx_xenium_v1_transcript_qv_f32`. The recipe collects the per-decoded-transcript Phred-scaled quality value (`qv`, capped at 40.0) that Xenium Onboard Analysis 1.0.2 writes to `transcripts.csv.gz`. It emits one native little-endian float32 stream per Xenium V1 run.

This is the first in situ imaging spatial transcriptomics source in the corpus. Existing quality-score families are integer u8 Phred values from sequencing: `ena_fastq_quality_phred`, `bam_read_mapq_u8` and `malariagen_pf7_vcf_genotype_quality_u8`. The nearest spatial family, `cellxgene_kuppe_mi_visium_lognorm_expression_f32`, holds gene-expression values, not optical decoding confidence.

Strict v2 measured the recipe STRONG:
- nearest family `tr_train:appl_misc`: fdist 0.399, d_bf 1.18, c_top3 1.80
- production gap: −12.66%

## Source and rights

- **Source:** official 10x Genomics CloudFront distribution, `https://cf.10xgenomics.com/samples/xenium/1.0.2/<run>/<run>_transcripts.csv.gz`.
- **Pinning:** each object's total size and ETag are pinned in `scripts/runs.tsv`, along with the SHA-256 of its 150,000,000-byte prefix.
- **Runs (10):**
  - FFPE human breast: IDC_Big_1, IDC_Big_2, IDC, ILC, IDC_With_Addon, ILC_With_Addon.
  - Fresh-frozen mouse brain: MultiSection_1, MultiSection_2, MultiSection_3, Coronal.
- **License:** CC BY 4.0. Each of the five dataset pages states: "This dataset is licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0) license."
  - The live pages are behind a browser checkpoint, so the evidence is five pinned raw Wayback `id_` snapshots (`scripts/pages.tsv`).
  - `download.sh` re-checks each snapshot for the licence sentence, the CC BY link, the run directory and "Onboard Analysis 1.0.2".
- **Coverage of the exact object:** the pages link `<run>_outs.zip`. The Coronal `outs.zip` central directory lists `transcripts.csv.gz` at 1,376,467,266 bytes uncompressed, identical to the pinned standalone object. The standalone file is therefore the licensed bundle member.
- **Exclusions:**
  - `Coronal_Subset_CTX_HP` is a cropped duplicate of Coronal.
  - The 1.0.1 runs Rep1 and Rep2 are left out to keep one software version.
  - Later Onboard versions are left out.
  - 1.0.2 paths that return 403 are left out.

## Shape and conversion

- **Natural record:** one Xenium run (one tissue section).
- **Bounded prefix:** the ten full files hold about 615M transcripts, about 2.5 GB as float32, which is above the 1 GB cap. Each sample is therefore the `qv` column of all complete rows in a fixed leading 150,000,000-byte prefix of the run's gzip file, following the `bam_read_mapq_u8` precedent.
  - Rows are in `transcript_id` order, which follows the field-of-view tiling.
  - A prefix covers the leading FOVs, about 1/10 to 1/27 of each file.
- **Decode:** `zlib.decompressobj(31)` streaming inflate, then drop the trailing partial line.
- **Parse:** `csv.reader` with an exact header match; `qv` is located by name.
- **Token rules:** every token must be finite, lie in [0, 40], and be the shortest round-trip decimal of a binary32 value. Any violation is fatal.
- **Packing:** `struct.pack('<f', float(tok))` reproduces the Onboard float32 exactly.
- **Rows kept:** all complete rows, including NegControlProbe, NegControlCodeword and BLANK features. Literal `-0.0` tokens on negative-control rows are preserved bit-exact.
- **Not emitted:** coordinates, transcript ids, cell ids and gene names.

## Accepted output

- Primary samples: 10
- Primary values: 46,152,342
- Primary bytes: 184,609,368
- Minimum sample: 4,467,251 values (IDC_With_Addon)
- Median sample: 4,629,078 values
- Maximum sample: 4,725,736 values (IDC_Big_1)
- Distinct values per sample: 194,112 to 280,040
- Fraction at the 40.0 cap: 0.499 to 0.722
- Mean: 31.24 to 34.69
- Download: 1,501,232,493 bytes (10 × 150,000,000-byte prefixes plus 1,232,493 bytes of snapshots)
- Aggregate SHA-256 of sample SHA-256s: `7c6897d0ffda9d2dbf0ffdfb13df93ca02161993e8da821165630fb22bd9bc8b`

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed in 35 s.
  - It independently re-derives every sample (wbits=47 inflate, split after the last comma, no csv module) and requires byte equality.
  - It also checks the pinned prefix SHA-256 values.
  - `build.sh` and `verify.sh` make no network calls.
- **Bytes:** I inspected all 10 samples with `struct`.
  - Below-cap values are high-entropy: the low mantissa byte carries 6.9 to 7.9 bits.
  - Only 20 to 40 of about 200k distinct below-cap values per run are f16-exact, so float32 is the honest width.
  - The only sign-bit values are 7 literal `-0.0` tokens (the README says 8; cosmetic).
  - I saw the IDC_Big_2 plateau value 39.74052 (7.3%) directly in the source CSV across many genes.
  - Raw rows confirm one decoded transcript per value, with calibrated qv levels per codeword. This is a genuine quality score.
- **Rights:** I read all five snapshots myself and confirmed the CC BY 4.0 sentence, the Onboard 1.0.2 statement and the run links. The `outs.zip` central-directory probe confirmed the standalone file is the bundle member. No credentials in any script.
- **Novelty:** `novelty.py` finds no URL or term hits outside this candidate, and 0/0/0 on type, instrument and archive. The vocabulary neighbours are u8 Phred and genotype-quality families, so I labelled it `new_source`.
- **Homogeneity:** one quantity, one scale, one instrument line and one Onboard version. Per-run distributions are coherent.
- **Volume:** 10 samples is under the ~20 guidance, but it is essentially the whole licensed, reachable 1.0.2 population. Adding more runs would mean mixing software versions.
