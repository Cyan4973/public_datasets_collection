# HPRC ONT R10.4.1 ultra-long per-read molecule length uint32 development

## Outcome

Accepted `hprc_ont_r1041_ul_dorado_read_length_u32`. It holds the per-read basecalled molecule length, `sequence_length_template` in bases, from the per-flowcell dorado 0.9.1 sequencing summaries of the UCSC HPRC Year-3 R10.4.1 ultra-long Oxford Nanopore submission.

This family is distinct from the accepted `hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8`. That recipe stores per-CpG base-modification likelihoods decoded from modBAM prefixes. This recipe stores the fragment-length distribution of the ultra-long library, one value per sequenced DNA molecule, from a different object (the `*_summary.txt.gz` QC table). It is also distinct from `encode_rnaseq_star_bam_template_length_i32`, which holds short-read paired-end insert sizes rather than single-molecule lengths. No sequencing read-length family exists locally or downstream.

## Source and rights

- Source: `s3://human-pangenomics/submissions/9C2CC113-CBD3-47C7-B741-37550879BA49--UCSC_HPRC_NANOPORE_YEAR3_R10/`, accessed over anonymous HTTPS (us-west-2).
- Pool: 144 `*_dorado0.9.1_sup5.0.0_5mCG_5hmCG_summary.txt.gz` objects over 66 individuals (14.89 GB).
- Selection: the first summary per individual by sorted key (always flowcell 1), then every 3rd individual in sorted ID order, giving 22 objects.
- Pinning: each object is pinned by size and S3 ETag in `scripts/summaries.tsv` (LastModified 2025-08-01), together with its `_summary_stats.txt` sidecar.
- Exclusions: the dorado 0.9.5 and 1.1.1 re-basecalls.
- Compressed download: 2,385,713,331 bytes (72.0-173.4 MB per summary).
- License: CC0 1.0. The AWS Open Data registry entry `awslabs/open-data-registry/datasets/hpgp-data.yaml` states `License: "[Creative Commons CC0 1.0 Universal](...)"` for `arn:aws:s3:::human-pangenomics`. `download.sh` re-fetches it and checks it on every run.

## Shape and conversion

Each natural record is one complete PromethION flowcell sequencing summary. One sample is the full per-read length series of that flowcell, in native dorado output order. That order interleaves pod5 input files and is partly length-batched, not strictly chronological.

The build asserts the exact 12-column dorado header, locates `sequence_length_template` by name, parses it with `int()` and writes it as little-endian uint32. The policy drops zero-length rows; none occurred. Read IDs, run IDs, channel, mux, timestamps, durations, q-scores and barcodes are discarded. The stats sidecars (read_N50, Gb) are used only for validation.

## Accepted output

- Primary samples: 22 (22 individuals, flowcell 1 each)
- Primary values: 51,665,463
- Primary bytes: 206,661,852
- Minimum sample: 1,547,121 values (NA18570)
- Median sample: 2,168,123 values
- Maximum sample: 3,793,883 values (HG02965)
- Global value range: 5 b to 2,126,121 b. Per-sample medians are 9.1-22.5 kb and read N50 is 68.6-145.9 kb.
- Values above 65,535: 11.3-28.3% per flowcell
- Zero-length rows dropped: 0. Duplicate read_ids: 0.
- Sidecar agreement: the sum of lengths matches Gb and the read N50 matches read_N50 within 1e-4 on all 22 flowcells.
- Aggregate SHA-256 of the samples concatenated in ordinal order: `72277e1b7fd197469b04f276ea37e7fe7d17d96bcc6abd79f31cfdafbe1dee09`

## Judge checks

- `gate.py staging/hprc_ont_r1041_ul_dorado_read_length_u32`: PASS with no warnings.
- `bash staging/<id>/verify.sh`: exit 0 (81 s). It independently re-derived all 22 samples byte for byte with a raw zlib multi-member inflater and a byte-level TAB split, and it checked the index fields, the stored-dtype min/max, the scope, the floors and the manifest totals.
- Bytes: I decoded 8 samples with `struct '<I'`.
  - Distinct values: 174k-259k per sample.
  - Mode share: at most 0.03%.
  - Adjacent-equal pairs: 0.01%.
  - No value is at or above 2^24, and 11-28% are above 2^16.
  - Lag-1 autocorrelation of log-length is about 0.63, which is real dorado batching structure.
  - In the source TSV, median bases per template_duration is about 390 b/s, consistent with R10.4.1 at 400 bps.
  - All sample SHA-256s are distinct.
- Rights: I fetched the live hpgp-data.yaml and confirmed the CC0 line and the bucket ARN. I scanned the scripts and found no credentials.
- Novelty: `novelty.py --terms`, `--type/--instrument/--archive` and `--vocabulary` found no read-length family. A manual grep of `datasets/` and `staging/` manifests found no prior use of the summary objects. `novelty.py --url` crashed on an unrelated bracketed URL in some existing manifest; this tooling bug should be fixed separately.
- Strict v2 (driver): OK. Nearest is ebsd_di_dot_product_f32 at fdist 0.343, and gap_pct is -3.4. There were no redundant series, sibling clones, fill warnings or interleave warnings.
- Volume: 22 samples, about 2x the downstream ~100 MB sub-sample. All 66 individuals (about 7.2 GB) would exceed the 5 GB per-candidate cap.
- Cosmetic note: the manifest `semantic_meaning` and the README still quote probe-era medians (7-11 kb) and N50 (80-110 kb). The realized values are 9.1-22.5 kb and 68.6-145.9 kb. These are descriptive statistics, not scope claims, so they do not block acceptance.
