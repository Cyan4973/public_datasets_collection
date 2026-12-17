# HPRC ONT R10.4.1 ultra-long: per-read basecalled molecule length (uint32)

Every value is the length in bases of one sequenced DNA molecule. It is the
`sequence_length_template` column of the per-flowcell dorado 0.9.1 sequencing
summaries of the UCSC HPRC Year-3 R10.4.1 ultra-long (UL) Oxford Nanopore
submission on the CC0 AWS Open Data bucket `s3://human-pangenomics`. One
sample holds the full per-read length series of one PromethION flowcell, in
file order.

## What the quantity is

Each row of a dorado sequencing summary describes one read, i.e. one DNA
molecule that passed through a nanopore. `sequence_length_template` is the
number of bases dorado called for it. The column is therefore the measured
**fragment-length distribution of the UL library**, shaped by HMW DNA
extraction, minimal shearing and pore translocation. It is the primary QC
metric of ultra-long sequencing: the read N50 (about 80-110 kb here) and the
100 kb+ / 1 Mb+ "whale" read counts in the submitter's stats sidecars are
computed from it. It is a physical measurement, not a text length, record
size or other proxy, even though it is stored in a text table.

Probe statistics (2026-12-16; ~92k rows from the head of HG00140_1 and 64k
rows from HG01123_1): median 7.3-11.2 kb, p90 ~99 kb, no zeros, and 16-20%
of values above 65,535. Over the full build, values range from 5 b to
2,126,121 b (per-flowcell max 1.30-2.13 Mb), and 11-28% of values per
flowcell exceed 65,535, so the values genuinely use the upper bytes of
uint32. The very short reads (under about 100 b) are a small tail of
adapter-only and fragment events, which are kept as published.

## Source and selection

- License: CC0 1.0. The AWS Open Data registry entry
  (`awslabs/open-data-registry/datasets/hpgp-data.yaml`, resource
  `arn:aws:s3:::human-pangenomics`) says `License: "[Creative Commons CC0 1.0
  Universal](https://creativecommons.org/publicdomain/zero/1.0/deed.en)"`.
  `download.sh` re-fetches it and checks it on every run.
- Submission: `submissions/9C2CC113-CBD3-47C7-B741-37550879BA49--UCSC_HPRC_NANOPORE_YEAR3_R10/`.
  The 2026-12-16 listing has 461 keys, including 144
  `*_dorado0.9.1_sup5.0.0_5mCG_5hmCG_summary.txt.gz` over 66 individuals
  (14.89 GB).
- Selection (`discover.sh`, output in `scripts/summaries.tsv`): take the
  first dorado0.9.1 summary per individual by sorted key (always flowcell 1),
  then every 3rd individual of the 66 in sorted ID order. That gives **22
  flowcells from 22 individuals**, 2.386 GB of gzip in total. Each object is
  pinned by size and S3 ETag. The dorado0.9.5 and dorado1.1.1 re-basecalls
  are excluded so that one basecaller build and one model apply. The Year-1
  Guppy R9.4.1 data and other R9 or non-UL runs are not part of this
  submission and are not used.
- Homogeneity: one submission, one library protocol (UL), one chemistry
  (R10.4.1 e8.2, 400 bps, PromethION), one basecaller (dorado 0.9.1,
  `sup@v5.0.0` + `5mCG_5hmCG`), one unit (bases). The individuals are
  1000G/HPRC LCL DNA processed by the same lab protocol. Per-flowcell N50
  varies (library yield), but the generating process is the same.

## Pipeline

1. `download.sh` fetches the CC0 registry entry and checks its license line.
   For each pinned summary and stats sidecar, a HEAD request checks size and
   ETag, then a one-byte liveness GET runs, then a resumable `curl -C -`
   fetch into `.part` (no `--max-time`). The script then re-derives the S3
   ETag: plain MD5, or for multipart uploads the MD5 of the 64 MiB part MD5s.
   It fully inflates the gzip stream (CRC32/ISIZE) and requires the exact
   12-column header (`filename read_id run_id channel mux start_time
   duration template_start template_duration sequence_length_template
   mean_qscore_template barcode`), 12 fields on the first rows, at least
   100k rows, and a well-formed stats sidecar. It writes
   `download_inventory.tsv` with the SHA-256 of each file.
2. `build.sh` (`scripts/build_lengths.py`, stdlib `gzip`) asserts the
   header, locates `sequence_length_template` by name, and writes every
   value > 0 as `<I` in file order to
   `samples/<id>/ont_ul_read_length_u32/<ordinal>_<individual>.bin`.
   Zero-length rows are dropped and counted. A malformed row, a non-integer
   value, or a value >= 2^32 is fatal. Read IDs, run IDs, channels, mux,
   timestamps, durations, q-scores and barcodes are discarded. No q-score or
   length filter is applied: all reads in the published summary are kept.
3. Cross-check (validation only, the sidecar is never payload): the sum of
   emitted lengths must be within 15% of the sidecar's `Gb`, and the read N50
   of emitted lengths within 15% of `read_N50`. A difference above 3% is
   logged as a warning. The per-file ratios are in
   `filtered/<id>/ingest_stats.json`.
4. `verify.sh` (`scripts/verify_lengths.py`) independently re-inflates each
   summary with a raw `zlib` multi-member decoder, splits bytes on TAB, and
   re-derives the `<I` stream. It checks SHA-256 and size against each
   sample file, min/max from the stored uint32 values, the index fields, the
   22-flowcell / 22-individual scope, the floors and the manifest totals. It
   also rejects constant series, series with fewer than 1,000 distinct
   values, and series with fewer than 1% of values above 65,535.

## Notes and caveats

- Row order is dorado's write order. Reads are grouped by pod5 input file
  and are not strictly chronological. The order is kept as published.
- Dorado read splitting: the summary has no `parent_read_id` column, so split
  reads cannot be identified from it. In the probe there were no duplicate
  read_ids. The build counts duplicate read_ids per file
  (`duplicate_read_ids` in `ingest_stats.json`) and keeps every row as
  published.
- Realized scale (build 2026-12-17): 22 samples, 51,665,463 values,
  206,661,852 bytes of primary output. Flowcells range from 1.55M to 3.79M
  reads, and 11-28% of values per flowcell exceed 65,535. No zero-length
  rows and no duplicate read_ids were found in any of the 22 files. The sum of
  lengths and the read N50 match the sidecar `Gb` and `read_N50` to within
  1e-4 for every flowcell. Extraction ratio is about 9% (about 46 compressed
  bytes per row for 4 output bytes). That is acceptable because
  no leaner source of the per-read lengths exists (the BAMs are 20-110 GB
  each).
- Nearest local families: `hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8` (same
  submission, different file and quantity: uint8 per-CpG modification
  probabilities from modBAM prefixes), `zenodo_nanopore_slow5_i16` (raw
  nanopore current) and the staged ENCODE BAM TLEN (short-read insert sizes).
  No sequencing read-length family exists locally or downstream.
