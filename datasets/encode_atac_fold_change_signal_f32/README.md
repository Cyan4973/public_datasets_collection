# ENCODE ATAC-seq fold-change signal, chr22 (float32)

Native float32 chromatin-accessibility signal: the MACS2 fold enrichment of
Tn5 insertion pileup over the local-lambda control. Values are read from
ENCODE ATAC-seq "fold change over control" bigWig tracks, restricted to
chromosome 22, with one sample per track.

## Scope

- Query: released GRCh38 ATAC-seq bigWig files, output_type `fold change over
  control`, lab `/labs/encode-processing-pipeline/`. On 2026-11-30 this
  returned 793 files.
- Output variant: per-replicate tracks only (step
  `atac-seq-signal-generation-step-v-1-0`, 636 files). Pooled-replicate tracks
  are excluded, so every file is the same kind of output.
- One file per experiment: lowest biological replicate, then technical
  replicate, then accession. This leaves 464 experiments.
- One experiment per biosample term name (lowest ENCSR accession). This
  leaves 206 representatives.
- 50 representatives taken at evenly spaced ranks of (file_size, accession),
  which spans the sequencing-depth range: 31 cell lines (many of them 1000
  Genomes LCLs), 14 tissues, 4 primary cells and 1 in-vitro differentiated
  sample. Pipeline releases are ENCODE4 v1.9.1 (44), v1.10.0 (4) and v1.8.0
  (2); all use the same signal-generation step.
- Fixed chromosome: `chr22` for every file. No other chromosomes, and no
  random, Un, EBV or alt contigs.

`discover.sh` and `scripts/select_files.py` document the selection.
`sources.tsv` freezes it, with accession, experiment, biosample, file_size,
md5sum and the public S3 URL. `download.sh` never re-runs the search.

## Download (range requests only)

Whole files are 99 MB to 5.3 GB each (62.3 GB for the 50). `download.sh`
fetches about 2% of that from `https://encode-public.s3.amazonaws.com/`. Per
file it fetches:

1. `head.bin`: bytes `[0, fullDataOffset+8)`. This holds the 64-byte header
   (`<IHHQQQHHQQI` plus u64 extensionOffset), the zoom headers, the chrom B+
   tree and the u64 data-block count.
2. `index.bin`: the complete full-resolution R-tree, from `fullIndexOffset` to
   the first zoom `dataOffset`.
3. `chr22.bin`: the contiguous byte span of all chr22 data blocks.

Every response must be HTTP 206 with `Content-Range: bytes a-b/<pinned
file_size>`, and `--max-filesize` stops a server that ignores the range.
The whole-file md5 cannot check a partial fetch, so validation is structural
instead. `plan` requires the following:

- the data count equals the number of R-tree leaves;
- all blocks tile the data section without gaps, end exactly at
  `fullIndexOffset`, and each covers a single chromosome;
- the chr22 blocks form one consecutive run in genomic order.

`check-span` then decompresses every chr22 block and checks the chromId,
section type 1, `24 + 12*itemCount` payload length, the agreement of section
bounds with the R-tree leaf, and non-overlapping intervals. The sha256 of each
part is recorded in `download_plan.tsv`. `download.sh` also re-fetches the
ENCODE data-use policy page and fails if the policy sentence is missing.

Expected transfer: about 1.2 GB, of which about 0.84 GB is chr22 spans and
about 0.33 GB is R-tree indexes.

## Build and verify

`build.sh` (`scripts/build_samples.py`, using `scripts/bigwig.py`) works as
follows:

- It zlib-decompresses each chr22 block in file-offset order, which is also
  genomic order.
- It accepts only type-1 (bedGraph) sections. Types 2 and 3 are fatal.
- It keeps the float of every `<IIf` item and writes
  `samples/<id>/atac_fold_change_chr22_f32/<ACC>.chr22.f32` as little-endian
  float32.
- Start and end coordinates are validated but not emitted.
- NaN, infinite or negative values are fatal. bigWig has no missing-value
  sentinel.
- Index rows also carry the accession, biosample, block count, covered bp,
  min, max, distinct-value count, zero fraction and mode fraction.

`verify.sh` (`scripts/verify_samples.py`) does not import the build parser.
It re-parses the header and chrom tree with its own code, finds the chr22
blocks by a top-down R-tree overlap query, and decodes them with
`struct.iter_unpack`. It then compares the result byte-for-byte with each
sample and re-checks the index fields and the manifest totals. It rejects:

- constant samples;
- samples with fewer than 100 distinct values;
- samples whose zero fraction or most-common-value fraction exceeds 50%;
- duplicate samples.

## Authoring-time evidence

- `scripts/bigwig.py selftest` builds a synthetic bigWig (4 chroms, a
  two-level R-tree, zlib blocks) and checks exact round-trip. It also checks
  that a bad magic, a truncated span and a wrong chromId are rejected.
  `download.sh` runs it first.
- One whole file, ENCFF096NDM (343 MB), was fetched by mistake during
  probing. Its md5 matched the pinned `2048b865…`, so it was used as a check:
  - the planned chr22 span decodes to 931,666 values;
  - the bp-weighted sum of the decoded values equals the file's own zoom-level
    `sumData` for chr22 to within 2.5e-10 relative;
  - min and max match exactly, and the zoom `validCount` equals the covered bp
    (50,808,512).
- Value statistics: on ENCFF096NDM, chr22 has 6.4% zeros, 18,941 distinct
  values, and its most common value (0.74244, a background-lambda multiple)
  covers 7.6% of values. ENCFF743VUH (smallest file) has 279,708 values and
  10.7% zeros. Adjacent items never repeat a value, because bedGraph merges
  runs.

## Realized output (build 2026-11-30)

- Download: 1,105,208,561 bytes in total under the dataset's `.data` dirs.
- Primary: 50 samples, 154,623,699 float32 values, 618,494,796 bytes.
- Sample sizes run from 279,708 values (ENCFF743VUH) to 14,321,255 values
  (57.3 MB), with a median of about 1.76M values.
- Zero fraction: 1.35% over all values. Per sample it ranges from 0.03% to
  12.6%.
- Most-common-value fraction is at most 18.9% per sample (ENCFF890LTR). In
  most samples the mode is a non-zero background-lambda ratio.
- Distinct values per sample: 14,318 to 498,810.
- Every chr22 section was type 1 (bedGraph). No type 2/3 sections were seen.

## Caveats

- MACS2 writes the bedGraph values as text rounded to 5 decimals, and
  bedGraphToBigWig stores them as float32. That float32 is the native
  storage, and it is emitted unchanged. Because of the rounding, the mantissas
  carry decimal structure.
- Low-coverage regions produce many small-integer multiples of the local
  lambda ratio, and closed or unmappable regions give zeros. The zero and mode
  fractions are reported per sample in the index.
- License: the ENCODE Data Use Policy for External Users ("may freely
  download, analyze and publish results based on any ENCODE data without
  restrictions") is a policy statement, not a CC licence. It is the same basis
  as the accepted `encode_methylation_pct_u8`.
