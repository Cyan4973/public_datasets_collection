# ENCODE3 WGBS Bismark alignments: per-base methylation call codes (XM:Z), uint8

Each sample holds the Bismark **per-base methylation call string** (BAM aux tag
`XM:Z`) of every complete aligned read in the first 2 MiB of one ENCODE3
whole-genome bisulfite sequencing alignment BAM. There is one BAM per
experiment, for all 45 released GRCh38 ENCODE3 WGBS experiments processed by
the **single-end Bismark v0.15.0 / Bowtie1** branch of the ENCODE DNA
methylation pipeline. Codes are kept as the stored ASCII bytes (one `uint8`
per read base). Reads are concatenated in native file order, which is
Bismark output order (`SO:unsorted`).

| code | byte | meaning |
| --- | --- | --- |
| `.` | 0x2E | base is not a reference cytosine on the read's converted strand |
| `z` / `Z` | 0x7A / 0x5A | CpG cytosine, unmethylated / methylated |
| `x` / `X` | 0x78 / 0x58 | CHG cytosine, unmethylated / methylated |
| `h` / `H` | 0x68 / 0x48 | CHH cytosine, unmethylated / methylated |
| `u` / `U` | 0x75 / 0x55 | unknown context (CN/CHN), unmethylated / methylated |

- Source: the ENCODE portal search, frozen in `sources.tsv` by `discover.sh`.
  The bytes are range-fetched from the public `encode-public` S3 bucket
  (`cloud_metadata.url`, a stable object URL).
- License: the ENCODE Data Use Policy for External Users, which says "External
  data users may freely download, analyze and publish results based on any
  ENCODE data without restrictions"
  (https://www.encodeproject.org/help/citing-encode/). `download.sh` re-fetches
  the page and fails unless that sentence is present. This is a policy
  statement, not a CC licence. The same policy backs the accepted
  `encode_methylation_pct_u8`, `encode_rnaseq_star_bam_template_length_i32`,
  `encode_hic_intrachrom_1mb_contact_counts_u32` and
  `encode_atac_fold_change_signal_f32`.
- Format references: SAMv1 §4.2 (BAM records and aux types) and the Bismark
  user guide (the `XM` methylation call string).

## Population and selection (`discover.sh`, `scripts/select_files.py`)

The portal search (`type=File`, `assay_title=WGBS`, `file_format=bam`,
`status=released`, `analyses.pipeline_award_rfas=ENCODE3`, `assembly=GRCh38`)
returned 203 alignment BAMs from 112 experiments on 2026-12-21. They come from
two distinct branches of the pipeline:

| branch | software | layout | files | experiments |
| --- | --- | --- | --- | --- |
| dme-align-se 1.1 (kept) | Bismark 0.15.0 `--bowtie1 -n 1 -l 28 --multi 2`, Bowtie 1.0.1, mott-trim.py | single-end, 82-107 bp | 116 | 45 |
| dme-align-pe 1.1 (excluded) | Bismark 0.15.0 `--bowtie2 -N 1 -L 28 --multi 4`, Bowtie2 2.1.0, trim_galore 0.4.1 | paired-end, 99-151 bp, interleaved mates | 87 | 67 |

The candidate card names Bismark + Bowtie1 and roughly uniform ~100 bp reads,
which describes the single-end branch only. The scout's figure of
"112 experiments" counted both branches. The recipe keeps one generation
process: the Bowtie1 single-end branch. The paired-end branch uses a different
aligner, trimmer, and read-length lattice (124/150 bp), and its consecutive
records are overlapping mate pairs. Both branches use the same code alphabet,
with nearly the same code mix in probes. Mixing them would still bundle two
production regimes into one family, so the paired-end branch is left out.

`select_files.py` re-checks every object field by field:

- format, output type, assay, assembly, status;
- award and pipeline RFA both ENCODE3;
- lab ENCODE Processing Pipeline;
- the exact software versions above;
- a submitted name ending in `_techrep.bam`;
- a well-formed S3 URL whose size matches.

It then keeps the **lexicographically lowest ENCFF accession per experiment**,
a rule fixed before any data was seen. `sources.tsv` pins the accession,
experiment, biosample, mapped read length, `file_size`, `md5sum`, S3 ETag
(from HEAD) and URL.

The 45 experiments cover 26 biosamples:

- 36 tissues: spleen, adipose, small intestine, stomach, psoas, heart
  chambers, aorta, lung, pancreas, colon, esophagus, adrenal, ovary, thymus,
  liver, bladder, and others;
- 5 cell lines: H1, H9, IMR-90, and the iPS lines DF 6.9 and DF 19.11;
- 4 in-vitro differentiated cell types.

Mapped read length is 100 bp for 33 experiments, 101 bp for 4, 85 bp for 4,
and 82, 86, 87 and 107 bp for one each.

## Download (`download.sh`, `scripts/fetch_one.sh`)

For each pinned BAM, one range GET fetches bytes 0-2097151 (a **fixed 2 MiB
prefix**). That is 94,371,840 bytes in total. The whole BAMs are 0.13-391 GB
(about 4.9 TB together) and are never fetched. Each response must meet all of
these:

- HTTP 206;
- `Content-Range: bytes 0-2097151/<pinned file_size>`;
- the pinned ETag;
- exactly 2,097,152 bytes.

The prefix must then pass `bsxm.py check`: full decode, header pins, every
record valid, and at least 5,000 complete reads. Only then is it renamed into
place and its sha256 written to `<acc>.ok`. Re-running skips validated files.

## Decode and build (`build.sh`, `scripts/bsxm.py`, `scripts/build_samples.py`)

1. Walk the BGZF blocks from offset 0. Each block size comes from its `BC`
   subfield. Inflate raw deflate and check CRC32 and ISIZE. The trailing
   partial block of the prefix is dropped; a malformed complete block is
   fatal.
2. Parse the BAM header. The header pins are fatal:
   - exactly one `@HD` with `SO:unsorted`;
   - **every** `@PG` is `ID:Bismark` or `ID:Bismark-<hex>` with
     `VN:v0.15.0`, `--bowtie1` in its CL, and no `-1`/`-2` mate files.
     Single-end ENCODE3 BAMs are merged outputs of per-chunk Bismark
     runs, so they carry one `@PG` per chunk.
   - chr1 length 248,956,422 (GRCh38).
3. Walk the records in file order and drop the trailing partial record. Each
   complete record must meet these checks, and any failure is fatal (no silent
   skipping):
   - refID/pos inside `@SQ`;
   - flag 0 or 16 (single-end mapped; Bismark writes no unmapped reads);
   - a printable, NUL-terminated name.

   Each record's aux area is walked **tag by tag by type** (`A c C s S i I f Z
   H B`, with B-array subtype × count) until it ends exactly at the record
   end. The code never searches for the substring `XMZ`. Exactly one `XM`
   tag of type `Z` must be present, with length equal to `l_seq` and every
   byte in `.zZxXhHuU`.
4. Append the XM bytes unchanged to `samples/<id>/xm_call_codes_u8/<acc>.u8`
   (primary). Write each read's XM length as little-endian `uint16` to
   `samples/<id>/xm_read_length_u16/<acc>.u16` (auxiliary). The auxiliary
   series preserves read boundaries; it does not count toward acceptance.

`bsxm.py selftest` builds synthetic BGZF/BAM inputs. Their reads have mixed
lengths and aux tags of every type (B arrays, H, A, f, i) placed before the
XM tag, plus a `Z` tag whose value contains `XMZ` as a substring trap. The
self-test checks:

- that the full decode is exact;
- that truncated prefixes decode to an exact whole-record prefix;
- that a corrupted CRC, a missing XM, an out-of-alphabet code, a paired flag,
  and wrong header pins (sort order, Bismark version, `--bowtie2`, mate files)
  are each detected.

## Verify (`verify.sh`, `scripts/verify_samples.py`)

The verifier does not import `bsxm.py`. It inflates each BGZF block as a gzip
member (zlib `wbits=31`, so zlib checks the trailer). It has its own header
parse, header and record pins, and aux walker. It re-derives both series and
compares bytes and sha256 against the sample files. It rejects:

- codes outside the alphabet;
- fewer than 5 distinct codes;
- a sample where any of `z`, `Z`, `x`, `h` is absent;
- a `.` fraction outside [0.50, 0.95];
- fewer than 5,000 reads;
- read lengths outside 1-255;
- a pinned accession without index rows.

It also checks the floors, the 1 GB cap and the manifest `sample_count` and
`total_size_bytes` of both series.

## What the stream looks like

Probes of 400 KB to 2 MiB prefixes of 5 of the pinned BAMs gave these code
fractions:

| code | fraction |
| --- | --- |
| `.` | 0.81-0.83 |
| `h` | 0.12-0.14 |
| `x` | about 0.037 |
| `Z` | 0.006-0.007 |
| `z` | 0.0015-0.002 |
| `H` | about 0.0006-0.002 |
| `X` | about 0.0002-0.001 |
| `u`/`U` | 0 |

H0 is about 0.86 bits per code and zlib -9 compresses about 7.2x. A 2 MiB
prefix holds about 13k-17k reads and 1.2-1.3M codes. Read lengths sit mostly
at the mapped read length, with a trimmed tail down to 30 bp.

The structure is native: runs of `.` broken by `h`/`x` context calls
(cytosines on the converted strand) and rare CpG calls. Read boundaries reset
the pattern every ~100 codes, and lowercase and uppercase of one context
encode the methylation state.

## Scope and caveats

- Realized output (build 2026-12-21): 45 primary samples, 60,435,439 codes
  (bytes) in total, 1,241,980-1,451,240 per sample (median 1,342,657),
  12,751-16,831 reads per sample. Auxiliary: 45 samples, 1,269,384 bytes.
  Realized code fractions across samples: `.` 0.810-0.834, `h` 0.114-0.139,
  `x` 0.037-0.051, `Z` 0.005-0.011, `z` 0.001-0.004, `H` 0.0004-0.0019,
  `X` 0.0001-0.0013, `u`/`U` absent. Pooled H0 0.89 bits/code; zlib -9
  ratio 6.7-7.2x per sample.
- **Bounded subset.** Each sample is the first 2 MiB of one BAM (protocol rule
  7), not the whole read stream. In an unsorted Bismark BAM, those are the
  first ~13k reads of the first merged chunk, in FASTQ order, so they come
  from effectively random genomic positions.
- **Natural record.** The natural record is one experiment's alignment BAM,
  read in file order. A single read's XM string (30-107 codes) is below the
  1,000-value median floor, so the sample is framed as a per-BAM read stream
  (prefix). This follows the accepted per-BAM read-stream families
  `bam_read_mapq_u8`, `encode_rnaseq_star_bam_template_length_i32` and
  `ena_prjna1286176_ion_s5_zm_flow_signal_i16` (per-read `ZM` arrays
  concatenated per BAM). Read boundaries are kept in the auxiliary series.
- **Fill.** `.` holds 81-84% of every sample, so a one-value-≥80% fill
  warning is expected. `.` positions are native calls and are not dropped.
- **Categorical codes.** The values are a 9-symbol categorical call alphabet
  stored as ASCII letters, not magnitudes. They are the native stored
  per-base call record that methylation extractors consume. The meaning is
  structured (context × methylated/unmethylated, lowercase/uppercase) but
  not ordinal. They are kept as stored code
  points rather than remapped.
- **Width.** `uint8` is the native width of one call byte.
- **Strict v2 (measured 2026-12-21, `tools/autocollect/strict_v2.py gate`).**
  Verdict STRONG, not redundant, no sibling clones. Nearest neighbours are
  the sparse u8 mask/class families: `conf_disambig_u8` (fdist 0.76,
  d_bf 1.20), `jsoc_hmi_sharp_patch_masks_u8` (0.84) and ESA WorldCover land
  cover (0.87), all far outside the clone thresholds (fdist < 0.15,
  d_bf < 0.05). Depth-3 best ratio 9.02 (top op `zl.range_pack`), production
  gap -0.47%. Mode share 0.827 raised the expected fill warning.
