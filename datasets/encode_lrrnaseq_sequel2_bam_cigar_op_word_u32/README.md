# ENCODE long-read RNA-seq (PacBio Sequel II) BAMs: native CIGAR operation words (uint32)

This recipe collects the native `uint32` CIGAR words (`op_len << 4 | op`) of
the alignment records in the first 8 MiB of compressed BGZF of one ENCODE
Processing Pipeline **long-read RNA-seq alignments BAM** per experiment. It
covers the 84 released human experiments whose raw data are all PacBio
Sequel II. Each sample holds one BAM, written as little-endian `uint32` in
native record order.

- Source: two ENCODE portal searches, frozen into `sources.tsv` by
  `discover.sh`. The data is range-fetched from the public `encode-public` S3
  bucket using each file's `cloud_metadata.url`, which is an unsigned stable
  object URL. `@@download` is not used because it answers with a 307 to a
  pre-signed URL.
- License: the ENCODE Data Use Policy for External Users. It says "External
  data users may freely download, analyze and publish results based on any
  ENCODE data without restrictions"
  (https://www.encodeproject.org/help/citing-encode/). `download.sh`
  re-fetches the page and fails unless that sentence is present. The same
  policy backs the accepted `encode_rnaseq_star_bam_template_length_i32`
  recipe and the other `encode_*` recipes.
- Format reference: the SAM/BAM specification (SAMv1 §4.2). In it,
  `uint32_t cigar[n_cigar_op]` stores `op_len << 4 | op` with
  `MIDNSHP=X` → 0..8.

## What the words look like

All files come from one pipeline version: minimap2 2.15-r905
`-ax splice -uf --secondary=no -C5`, then TranscriptClean 2.0.2, then
TALON 5.0 `label_reads`. The reads are full-length cDNA, so one read is
roughly one transcript isoform. A record's CIGAR is its exon/intron
structure: `S M N M N M ... M S`. Probe statistics (8 MiB and 1 MiB
prefixes):

| BAM | words | M | N | S | I+D | > 65535 | median | max |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ENCFF292UIE (H9) | 901,348 | 51.2% | 45.2% | 2.9% | 0.7% | 6.9% | 2,560 | 2,451,843 |
| ENCFF791WUV | 640,848 | 50.9% | 44.4% | 4.1% | 0.7% | 4.5% | 2,784 | 3,214,019 |
| ENCFF322UJU (K562) | 71,521 | 51.1% | 40.8% | 5.3% | 2.8% | 2.9% | 2,400 | 984,051 |

Intron (`N`) words over 4 kb set bits above 16. Isoforms of one gene repeat
whole exon/intron word tuples at short lags, so the stream has a strong
motif structure. Only a few thousand distinct words appear per 100k words.

## Selection (`discover.sh`, `scripts/select_files.py`)

1. File search for `file_format=bam`, `assay_title=long read RNA-seq`,
   `output_type=alignments`, `status=released`, `assembly=GRCh38`,
   `lab.title=ENCODE Processing Pipeline`. It returned 172 objects on
   2026-12-22.
2. The alignments File objects have no `platform`, so a second search lists
   every released long-read RNA-seq raw-data file (908 objects: fastq reads,
   subreads BAMs, nanopore signal). An experiment is kept only if **all** of
   its raw-data files are `Pacific Biosciences Sequel II`. This drops 16
   Sequel I and 29 ONT BAMs. 127 BAMs in 84 experiments remain.
3. Field re-checks: analysis step `long-read-rna-seq-filtering-step-v-2-0`
   with exactly TranscriptClean 2.0.2, TALON 5.0, samtools 1.9 and R 3.3.2.
   All 172 candidates share this, so there are no version outliers. The
   submitted name must be `*_labeled.bam` and the S3 URL must be well formed.
   The ETag and size are pinned from a HEAD request.
4. One BAM per experiment: lowest biological replicate, then lowest
   accession. That gives 84 BAMs covering 42 tissues (ENTEx/ENCODE4 donors),
   29 cell-line experiments, 9 in vitro differentiated, 2 primary-cell and
   2 "technical sample" experiments (LRGASP H1/endoderm mixes). Whole files
   are 95-878 MB (median 354 MB, 29.6 GB in total). Release dates run from
   2020-07 to 2022-04.

## Download (`download.sh`)

For each pinned BAM, bytes `0-8388607` are fetched (84 × 8,388,608 =
704,643,072 bytes). Every response must:

- be HTTP 206;
- have `Content-Range: bytes a-8388607/<pinned file_size>`;
- carry the pinned ETag.

An interrupted transfer resumes from the stored size, and its partial chunk
is kept only if the pins match. The completed prefix then goes through
`scripts/bamcigar.py check-prefix`, which checks:

- the BGZF magic `1f8b0804` and the `BC` subfield;
- that every complete block inflates with matching CRC32/ISIZE;
- the `BAM\1` magic;
- `@HD SO:coordinate` and `@PG minimap2 VN:2.15-r905`;
- at least 1,000 complete records with strict record checks.

HTML or any other payload is rejected and deleted.

## Build (`build.sh`, `scripts/build_samples.py`, `scripts/bamcigar.py`)

1. Inflate every complete BGZF block of the prefix and drop the trailing cut
   block.
2. Check `BAM\1`, then skip `l_text` and the `n_ref` reference entries.
3. Walk the records. Stop at the first record cut by the prefix end, so no
   partial CIGAR array is ever emitted.
4. Record policy: keep a record when FLAG lacks `0x4` and its reference is
   one of `chr1`-`chr22`, `chrX`, `chrY`.
   - Dropped and counted: unmapped records (`n_cigar_op = 0`, which
     contribute nothing anyway), ERCC/SIRV spike-in contigs (synthetic and
     unspliced), `chrM`, `chrEBV`, `*_random` and `chrUn_*`.
   - Secondary/supplementary records (`0x100`/`0x800`) would be kept in
     native order. None were seen in probes; minimap2 ran with
     `--secondary=no`, and only FLAG 0 and 16 occur.
   - If a record uses the >65535-op placeholder CIGAR `kSmN` with a
     `CG:B,I` tag, the `CG` array (the real CIGAR, same encoding) is emitted
     instead and counted. None are expected.
5. Write each kept record's words unchanged as little-endian `uint32` to
   `samples/<id>/bam_cigar_op_word_u32/<accession>.u32`.

A BAM is excluded (and logged) if it yields fewer than 20,000 words or if one
word fills 80% or more of it. `ingest_stats.json` and `samples.jsonl` record
per-file details:

- the op mix and the share of words above 65535;
- the first and last kept record (contig, 1-based pos);
- drop counts and the contig run order.

`bamcigar.py selftest` builds a synthetic BGZF/BAM file and checks it. The
file has per-contig chunks in non-canonical order, spike-in, chrM and chrUn
contigs, unmapped and supplementary records, and one 70,000-op `CG:B,I`
record. The test checks:

- full decode;
- that four truncated prefixes each decode to an exact prefix of the expected
  stream;
- that a corrupted byte is detected.

## Verify (`verify.sh`, `scripts/verify_samples.py`)

The verifier does not import `bamcigar.py`. It has its own parts:

- gzip-member inflation (`wbits=31`, discarding the unfinished last member);
- its own header parse and record walker;
- a BAI `bin == reg2bin(pos, pos + CIGAR reference span)` check on every
  mapped record, which validates that the CIGAR words were parsed at the
  right offsets (it passed on every probe record);
- its own record policy.

It compares bytes, sha256 and index fields with each sample and reproduces
the exclusions. It rejects:

- samples with fewer than 100 distinct words;
- samples where less than 0.1% of words exceed 65535;
- samples where the `N` fraction is below 5%;
- any op code above 8.

It also checks the floors, the 1 GB cap and the manifest
`sample_count`/`total_size_bytes`.

## Scope and caveats

- One sample is a **bounded prefix** of one BAM (protocol rule 7), not the
  whole alignment stream. It follows the `bam_read_mapq_u8` and
  `encode_rnaseq_star_bam_template_length_i32` bounded-BAM precedents.
  Realized build (2026-12-22): 84 samples, 0 excluded, 48,914,916 words,
  195,659,664 bytes, median 559,860 words per sample (range about 0.42-0.93
  M). Aggregate op mix M 50.2%, N 42.5%, S 6.3%, I 0.5%, D 0.6%; 3.5-13.8%
  of words per sample exceed 65,535. 70,033 records on spike-in and
  non-primary contigs were dropped; no unmapped, secondary, supplementary
  or CG-tag records were present in the prefixes.
- Strict v2 (`zlsim.py gate`, 2026-12-22): verdict OK, not redundant, no
  sibling clones; nearest 32-bit family at feature distance 0.315. It gives
  an advisory interleave warning at lag 2 (ratio 0.33). This is the native
  exon/intron alternation of spliced CIGARs (M, N, M, N, ...). Every word is
  one scalar field of the specification, not one component of a tuple, so
  the stream is kept in record order and not split by op code.
- **The prefixes do not all start at chr1.** These TALON-labeled BAMs are
  coordinate-sorted within each contig, but the contig chunks are
  concatenated in a file-specific order. Probes started at chr19, chr11,
  chr17, chr5, chr7, chr16, ERCC or SIRV spike-ins and unplaced contigs. Each
  sample therefore covers a different, file-dependent set of genes on one to
  a few chromosomes (recorded as `first_kept_record`/`last_kept_record`).
  This varies the gene content between samples. The spike-in and
  non-primary contigs are filtered out, so no sample mixes in the unspliced
  spike-in regime.
- The packed word mixes an op code (low 4 bits) with a length. This is the
  BAM specification's own typed field. It is emitted unchanged and not split
  into derived streams.
- Only the CIGAR words are emitted: no positions, names, sequence, qualities
  or tags.
