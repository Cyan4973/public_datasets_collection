# ENCODE total RNA-seq plus-strand unique-read RPM signal, chr22 (float32)

Native float32 RNA-seq coverage. Each value is the plus-strand pile-up depth
of uniquely mapped reads, normalized to reads per million (RPM), for one
constant-coverage bedGraph interval of chromosome 22. The values come from the
ENCODE4 bulk RNA-seq pipeline's `plus strand signal of unique reads` bigWig
tracks of total RNA-seq experiments, with one sample per track.

## Scope

- Query: released GRCh38 bigWig files, assay `total RNA-seq`, output_type
  `plus strand signal of unique reads`, lab ENCODE Processing Pipeline. On
  2026-12-21 this returned 1,236 files.
- One pipeline generation: analysis step
  `bulk-rna-seq-star-signal-generation-step-v-1-0` (881 files). This step is
  used by the ENCODE4 pipeline releases v1.1.0, v1.2.1, v1.2.3 and v1.2.4,
  all GRCh38 V29. The 355 older ENCODE3 GRCh38 V24 tracks
  (`lrna-pe/se-star-signal-step`) are dropped.
- One file per experiment: lowest biological replicate, then technical
  replicate, then accession. This leaves 607 experiments.
- One experiment per biosample term name (lowest ENCSR accession). This
  leaves 217 representatives, and all 217 are kept: 82 primary cells, 76
  tissues, 40 cell lines and 19 in-vitro differentiated samples. By pipeline
  release: v1.2.3 134, v1.2.1 51, v1.1.0 19, v1.2.4 13.
- Out of scope: `signal of all reads` tracks (multi-mapper fractional weights
  break the count lattice), the minus-strand track (a symmetric sibling of
  the plus strand), and the polyA, small RNA, eCLIP and PRO-cap assays.
- Fixed chromosome: `chr22` for every file.

`discover.sh` and `scripts/select_files.py` document the selection.
`sources.tsv` freezes it, with accession, experiment, biosample, pipeline
release, file_size, md5sum and the public S3 URL. `download.sh` never re-runs
the search.

## What the values are

STAR (`--outWigType bedGraph --outWigStrand Stranded --outWigNorm RPM`)
computes `count × 1e6 / N_unique` for each interval and writes it as `%.5f`
text. bedGraphToBigWig parses that text to IEEE-754 binary32, and the stored
binary32 is emitted unchanged.

So the values are binary32 renderings of 5-decimal-rounded multiples of a
per-library step, `step = 1e6 / N_unique`. They are not exact multiples. Every
value must satisfy `|v − k·step| ≤ 0.5e-5 + ½·spacing_f32(v)` for an integer
`k ≥ 1`, with one step shared by the whole file. The lattice check is
rigorous: it intersects the per-value intervals
`[(v − tol)/k, (v + tol)/k]` over all distinct values and requires the result
to be non-empty. It also requires the smallest value to be `k = 1` and the
implied `N_unique` to lie in [1e5, 1e10].

`download.sh` (via `bigwig.py check-span`) and `build.sh` run this check, and
`verify.sh` repeats it with its own implementation. A file whose values are
off the lattice, zero, negative or non-finite is fatal. In authoring probes
the check rejected the real values once ±2e-5 noise was added, once a single
half-step value was appended, and on lognormal continuous data.

## Download (range requests only)

Whole files are 20.6 MB to 737 MB each, 34.5 GB for the 217.
`download.sh` fetches about 1.8% of that from
`https://encode-public.s3.amazonaws.com/`. Per file it fetches:

1. `head.bin`: bytes `[0, fullDataOffset+8)`, via a 64 KB probe.
2. `index.bin`: the complete full-resolution R-tree, from `fullIndexOffset`
   to the first zoom `dataOffset`. The range is sized from the header offsets,
   so deeper libraries get their larger index (3.5 MB for the largest file,
   71 KB for the smallest).
3. `chr22.bin`: the contiguous byte span of all chr22 data blocks.

Every response must be HTTP 206 with `Content-Range: bytes a-b/<pinned
file_size>`. Transfers are stall-bounded (`--speed-limit 1024 --speed-time
120`) and have no hard `--max-time`. They are also resumable: curl's `-C`
cannot be combined with `-r`, so a partial `.part` file is extended by
requesting `[first+have, last]`, and each segment's Content-Range is checked
again. The resume path was tested by truncating a span, and the completed
file was sha256-identical.

The whole-file md5 cannot check a partial fetch, so validation is structural:

- the data count must equal the number of R-tree leaves;
- the blocks must tile the data section and end exactly at `fullIndexOffset`;
- every block must cover a single chromosome;
- the chr22 blocks must be one consecutive run in genomic order.

Every chr22 block is then decompressed and checked: the chromId, section type
1 (bedGraph only), the `24 + 12·itemCount` payload length, agreement with the
R-tree leaf, monotone non-overlapping intervals, and the RPM lattice. The
sha256 of each part is recorded in `download_plan.tsv`. `download.sh` also
re-fetches the ENCODE data-use policy page and fails if the policy sentence
is missing.

The realized transfer (2026-12-21) was 629,488,278 bytes in 651 range parts
(217 heads, 217 indexes, 217 chr22 spans), taking 1,036 s.

## Build and verify

`build.sh` (`scripts/build_samples.py`, using `scripts/bigwig.py`) works as
follows:

- It decompresses each chr22 block in file-offset (= genomic) order.
- It accepts only type-1 sections.
- It keeps the float of every `<IIf` item and writes
  `samples/<id>/rnaseq_plus_unique_rpm_chr22_f32/<ACC>.chr22.f32` as
  little-endian float32.
- Coordinates are validated but not emitted.
- Index rows add the accession, biosample, pipeline release, block count,
  covered bp, min/max (from the stored float32), distinct count, mode value
  and fraction, the fitted `rpm_step` with its feasible interval, the
  `implied_unique_reads` and `lattice_k_max`.

`verify.sh` (`scripts/verify_samples.py`) does not import the build parser.
It re-parses the header and chrom tree, finds the chr22 blocks by a top-down
R-tree overlap query, and decodes them with `struct.iter_unpack`. It then:

- compares the result byte-for-byte with each sample;
- re-fits the lattice with a different seed/refinement algorithm and requires
  the index step to lie in its feasible interval;
- re-checks the index fields and the manifest totals.

It rejects constant samples, samples with fewer than 1,000 values or fewer
than 100 distinct values, samples whose mode fraction exceeds 50%, and
duplicate samples.

## Authoring-time evidence (range probes, 2026-12-21)

- `scripts/bigwig.py selftest` builds a synthetic bigWig with lattice values
  (4 chroms, a two-level R-tree, zlib blocks) and checks exact round-trip and
  lattice recovery of N_unique. It also checks that a bad magic, a truncated
  span, a wrong chromId, an off-lattice value and a negative value are
  rejected. The bigWig parser is the one used by the accepted
  `encode_atac_fold_change_signal_f32`, which was checked there against a
  whole file.
- ENCFF604YPC (umbilical cord, smallest file, 20.6 MB): 28,220 chr22
  values, 432 distinct, step 0.0602577 (N_unique ≈ 16.6M), k_max 548, mode
  k=1 at 11.6%.
- ENCFF591XND (Caki2, 23.1 MB): 69,507 values, 4,779 distinct, step
  0.0130131 (N ≈ 76.8M), k_max 28,041 (max 364.9 RPM), mode fraction 2.4%.
- ENCFF198UIR (natural killer cell, largest file, 737 MB): 2,041,250 values,
  2,202 distinct, step 0.00264589 (N ≈ 378M), k_max 3,350, mode fraction
  2.6%.
- No zero values were seen, because STAR writes only covered intervals.
  Adjacent items never repeat a value, because bedGraph merges runs.

## Caveats

- chr22 is a bounded, pinned subset of each whole-genome track. This follows
  the accepted ATAC chr22 precedent: whole tracks would be about 50-100×
  larger.
- The lattice step differs per library (sequencing depth). Within a file the
  values are a heavy-tailed integer count times one constant, so the series
  has low cardinality relative to its length (hundreds to tens of thousands
  of distinct values).
- Per-file value counts span about 70× (28k to 2M values), following library
  depth.
- License: the ENCODE Data Use Policy for External Users ("may freely
  download, analyze and publish results based on any ENCODE data without
  restrictions") is a policy statement, not a CC licence. It is the same
  basis as the accepted `encode_atac_fold_change_signal_f32`,
  `encode_methylation_pct_u8` and `encode_rnaseq_star_bam_template_length_i32`.

## Realized build (2026-12-21)

- 217 samples, 102,866,547 float32 values, 411,466,188 bytes of primary
  output. Values per sample: min 28,220, median 380,409, max 2,041,250.
- Fitted RPM step: 0.00246 to 0.0603 (implied N_unique 16.6M to 407M,
  median 115M). lattice_k_max: 393 to 293,800 (median 4,770).
- Mode fraction: 1.6% to 17.2% (median 5.8%). Zero fraction is 0 everywhere.
  Per-sample max: 5.84 to 1,295 RPM.
- `verify.sh` re-derived all 217 samples byte-for-byte, and `gate.py`
  passed with no warnings.
