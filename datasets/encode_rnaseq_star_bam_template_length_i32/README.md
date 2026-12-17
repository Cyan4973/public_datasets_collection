# ENCODE STAR RNA-seq genome BAMs: observed template length (TLEN) at 8 pinned loci (int32)

BAM `TLEN` (signed observed template length in bp) of the alignment records in
8 fixed genomic loci of each released ENCODE Processing Pipeline **total
RNA-seq genome alignment BAM** that matches all of the following: GRCh38,
GENCODE V29, paired-end, 101 bp, cell line. All of them come from STAR 2.5.1b,
coordinate sorted, with `alignIntronMax` and `alignMatesGapMax` set to
1,000,000. Each sample holds one BAM, stored as little-endian `int32` in
native file order.

- Source: the ENCODE portal search, frozen in `sources.tsv` by `discover.sh`.
  The data is range-fetched from the public `encode-public` S3 bucket, using
  each file's `cloud_metadata.url`. That is a stable object URL, not a
  pre-signed redirect.
- License: the ENCODE Data Use Policy for External Users, which says "External
  data users may freely download, analyze and publish results based on any
  ENCODE data without restrictions"
  (https://www.encodeproject.org/help/citing-encode/). `download.sh` re-fetches
  the page and fails unless that sentence is present. This is a policy
  statement, not a CC licence. The same policy backs the accepted
  `encode_hic_intrachrom_1mb_contact_counts_u32`,
  `encode_atac_fold_change_signal_f32` and `encode_methylation_pct_u8`.
- Format reference: the SAM/BAM specification (SAMv1, sections 4.2 and 5.3).

## What TLEN looks like here

For a properly paired RNA-seq fragment, `TLEN` is the distance from the
leftmost to the rightmost mapped base of the pair. It is positive on the
leftmost mate and negative on the other. Spliced pairs span introns, so the
values are not plain insert sizes:

- the bulk sits at ±100-700 bp;
- a long tail runs up to the STAR mate-gap limit of about ±1,000,000 bp;
- about 1-2% of values exceed |32767| in the pinned loci.

Probe statistics for |TLEN|:

| BAM | values | p10 | p50 | p90 | p99 | max |
| --- | --- | --- | --- | --- | --- | --- |
| ENCFF677DEW | 404,796 | 136 | 388 | 4,326 | 33,865 | 996,093 |
| ENCFF007UXU | 201,779 | 188 | 433 | 7,501 | 48,838 | 998,399 |

Mirrored `+t, -t` values appear at short lags, and STAR multi-mapper copies
repeat one value in short runs. Both are native structure of the stream.

## Selection (`discover.sh`, `scripts/select_files.py`)

1. Portal search: `type=File`, `file_format=bam`, `output_type=alignments`,
   `assay_title=total RNA-seq`, `assembly=GRCh38`, `status=released`,
   `mapped_run_type=paired-ended`, `mapped_read_length=101`,
   `lab.title=ENCODE Processing Pipeline`,
   `biosample_ontology.classification=cell line`, `genome_annotation=V29`. It
   returned 109 files on 2026-12-16.
2. Every object is re-checked field by field. The checks also require STAR
   2.5.1b in `analysis_step_version`, a submitted name ending in
   `_genome.bam` (transcriptome BAMs are excluded), and a well-formed S3 URL
   whose size matches. Each file's S3 `ETag` comes from a HEAD request. All
   109 files pass.
3. `sources.tsv` pins the accession, experiment, biosample, replicates,
   `file_size`, `md5sum`, S3 ETag and URL. The set covers 38 experiments and
   27 cell lines. A549 dominates with 55 files, from the multi-time-point
   dexamethasone series. Every file is a separate library or replicate, so
   none is a duplicate.

The pin keeps one regime: same aligner version and parameters, read length,
library type, annotation and unit. The 150/76/50 bp sets, V24, single-end and
non-cell-line BAMs are left out.

## Download (`download.sh`, `scripts/fetch_one.sh`)

ENCODE publishes no `.bai` index (both `<url>.bai` and `.bai` beside the
`.bam` return 404). The 8 loci in `targets.tsv` are found by bisection
instead:

| locus | chrom | start |
| --- | --- | --- |
| 1 | chr1 | 10,000,000 |
| 2 | chr3 | 50,000,000 |
| 3 | chr5 | 140,000,000 |
| 4 | chr7 | 100,000,000 |
| 5 | chr11 | 65,000,000 |
| 6 | chr12 | 6,000,000 |
| 7 | chr17 | 40,000,000 |
| 8 | chr19 | 1,000,000 |

Steps for each file (6 files in parallel by default, `ENCODE_TLEN_PARALLEL`):

1. Fetch bytes 0-262143 and parse the BAM header. The checks are
   `@HD SO:coordinate`, `@PG ID:STAR VN:STAR_2.5.1b` with both 1,000,000 gap
   limits, and the GRCh38 lengths of the 8 target chromosomes. A file that
   fails is marked `excluded` and logged. The screener asked for this; no
   file is expected to fail.
2. For each locus, bisect the byte range `[lo, hi)`:
   - fetch 48 KiB at the midpoint;
   - find the first BGZF block and the first BAM record;
   - log the record's `(refID, pos)` in `keys.tsv` and delete the probe.
   Bisection stops when `hi - lo <= 256 KiB`. Probes are shared across loci,
   so later loci start from tighter brackets. Each file needs about 70-120
   probes.
3. Fetch the 2 MiB window `[lo, lo + 2,097,152)` and fully decode it. The
   window must contain records both before and after the locus start, plus at
   least 1,000 kept records.

Every range must be HTTP 206, with `Content-Range: bytes a-b/<pinned
file_size>` and the pinned ETag. The whole-file md5 cannot check a partial
fetch. Each file costs about 17-25 MB fetched (about 2.5 GB in total) and
about 17 MB kept on disk. The whole BAMs total 1.66 TB and are never
fetched. Re-running resumes: completed files are skipped, and a locus reuses
its logged probes. Bisection is deterministic given the file bytes. In
probes, one file took 90-140 s.

## Build (`build.sh`, `scripts/build_samples.py`, `scripts/bamtlen.py`)

For each window:

1. Find the first BGZF header that chains to 3 more valid headers and
   inflates with matching CRC32/ISIZE.
2. Inflate every complete block and drop the trailing partial block.
3. Resync onto a BAM record boundary. The sync point is the first offset
   where 64 consecutive records pass strict checks:
   - refID, pos and next_pos lie inside the `@SQ` lengths;
   - the read name is printable and NUL-terminated;
   - the sizes are consistent;
   - the BAI `bin` equals `reg2bin` of the CIGAR span;
   - the records are in coordinate order.
4. Walk every following record with the same checks. A failure here is
   fatal. Drop the trailing partial record.
5. Skip records whose `(refID, pos)` lies before the locus start.

Record policy: a record is kept when its flag has 0x1 (paired) and has
neither 0x4 (unmapped) nor 0x8 (mate unmapped). Under this policy TLEN 0
should not occur. Secondary alignments (0x100) are kept in native order and
make up about 2-5% of values in the probes. The pipeline does not set the
QC-fail or duplicate flags.

The kept TLENs of the 8 loci are concatenated in locus order and written as
`samples/<id>/bam_template_length_i32/<accession>.i32`. A sample is excluded
(and logged) if one value fills 80% or more of it, or if it has fewer than
100 distinct values. `ingest_stats.json` records:

- per-file fractions of zeros, of |TLEN| > 32767, and of secondary records;
- the top-value fraction;
- per-window byte offsets, sync offsets and first/last record keys (these are
  also in `samples.jsonl`).

`bamtlen.py selftest` builds a synthetic BGZF/BAM file with a header, spliced
and unspliced pairs, mate-unmapped records and unmapped tail records. It then
checks:

- full decode;
- truncated-prefix decode, which must give a prefix of the expected values;
- resync at four arbitrary byte offsets, which must give a contiguous run of
  the expected stream;
- that a corrupted byte is detected.

## Verify (`verify.sh`, `scripts/verify_samples.py`)

The verifier does not import `bamtlen.py`. It has its own parts:

- BGZF decoding as gzip members (wbits=31);
- its own BAM header parse of `head.bin`;
- its own first-block search and record-sync scan, which must match the
  offsets recorded by the build;
- its own record walker.

It applies the same locus and flag policy, then compares bytes and sha256 with
each sample file. It rejects:

- samples with fewer than 100 distinct values;
- samples where one value fills 80% or more;
- samples where zero TLEN exceeds 5%;
- any pinned accession that was neither built nor excluded.

It also checks the floors, the 1 GB cap and the manifest
`sample_count`/`total_size_bytes`.

## Scope and caveats

- Realized output (build 2026-12-16): 109 samples, 0 excluded, 30,050,668
  values, 120,202,672 bytes; 148,852-366,415 values per sample (median
  322,762). Zero-TLEN fraction is 0.0 in every sample. |TLEN| > 32767
  ranges from 0.4% to 4.3%, and the secondary-alignment share from 1.1% to
  4.5%. A549 samples (55) are larger (median about 351k values vs about
  200k for the others) because their windows hold more records per 2 MiB.
- One sample is a **bounded subset** of one BAM (protocol rule 7). It holds
  8 windows of about 20-60k records each, from the same 8 loci in every BAM,
  not the whole alignment stream. In low-depth BAMs a 2 MiB window
  spans several Mb of genome; in deep BAMs it spans only about 0.1-0.5 Mb.
- The loci were chosen to be gene-rich, mid-arm regions of different
  chromosomes. The point is to avoid the multi-mapper-heavy chr1 telomere
  and the rRNA-contig pileups, where a byte-fraction probe at 50% of one file
  landed on a single all-secondary position. The same loci are used for
  every BAM. The choice is a fixed parameter, not data-driven per file.
- The windows are concatenated in each sample, so there are 7 locus
  junctions per sample, inside an otherwise native coordinate-ordered
  stream.
- Most values fit in 16 bits. Only the spliced tail (about 1-2%) uses the
  upper bytes. TLEN is nonetheless a native int32 BAM field and routinely
  exceeds ±32767 here.
- Only TLEN is emitted: no POS, FLAG, MAPQ, names, sequence or qualities.
