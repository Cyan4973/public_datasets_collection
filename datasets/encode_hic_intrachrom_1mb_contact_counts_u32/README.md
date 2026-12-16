# ENCODE Hi-C raw intra-chromosomal contact counts at 1 Mb (uint32)

Observed (normalization NONE) Hi-C contact counts from the deepest released
ENCODE Processing Pipeline GRCh38 **contact matrix** (`.hic` v9, Juicer Tools
2.13.06, standard `inter_1.hic` output) of each biosample, for the chr1-22 and
chrX intra-chromosomal matrices at the 1,000,000 bp resolution. Each sample
holds one chromosome of one file: the nonzero cell counts, in native block
record order, as little-endian `uint32`.

- Source: ENCODE portal search (frozen in `sources.tsv` by `discover.sh`),
  data range-fetched from the public `encode-public` S3 bucket.
- License: ENCODE Data Use Policy for External Users, "External data users may
  freely download, analyze and publish results based on any ENCODE data
  without restrictions" (https://www.encodeproject.org/help/citing-encode/).
  `download.sh` re-fetches the page and requires the sentence. This is a
  policy statement, not a CC licence. The same policy backs the accepted
  `encode_atac_fold_change_signal_f32` and `encode_methylation_pct_u8`.
- Format reference: https://github.com/aidenlab/hic-format/blob/master/HiCFormatV9.md

## Selection (`discover.sh`, `scripts/select_files.py`)

1. Search: `type=File&file_format=hic&output_type=contact matrix&lab.title=ENCODE
   Processing Pipeline&assembly=GRCh38&status=released`, which returned 238 files
   on 2026-12-16.
2. Explicit re-filter of every object: file_format `hic`, output_type
   `contact matrix`, assay_term_name `HiC`, assay_title `in situ Hi-C` or
   `intact Hi-C`, assembly GRCh38, lab ENCODE Processing Pipeline, status
   released, submitted_file_name `*/inter_1.hic`. This drops the 6 dilution
   Hi-C files. MAPQ-variant, haplotype-specific, ChIA-PET and mm10 outputs never
   pass these filters.
3. One file per `biosample_ontology.term_name`: the largest `file_size` (ties go
   to the lowest accession). That gives 118 biosamples.
4. Probe the header, master index and chr1 matrix metadata of each file. Reject
   any version other than 9. Keep files whose **chr1 1 Mb sumCounts >= 5e7**:
   94 files (77 intact, 17 in situ; 45 tissue, 27 cell line, 20 primary cell,
   2 in vitro differentiated). The threshold was first planned at 2e7. It was
   raised after probes showed that maps below about 5e7 often keep every
   1 Mb count at or below 65535, so uint32 would only widen uint16 for them.

`sources.tsv` pins accession, file_size, md5sum, URL, version, footerPosition
(master index) and the chr1 1 Mb sumCounts for every file. `download.sh` fails
on any mismatch.

## Download (`download.sh`)

For each pinned file, `download.sh` fetches only:

- the header: bytes 0-32767, extended to 256 KiB if needed;
- the master index: 16 KiB at the pinned footerPosition;
- a 2 KiB prefix of each chr1-22/chrX `i_i` matrix metadata record, or the
  full record if the 1 Mb entry lies beyond the prefix;
- every 1 Mb zlib block of those matrices. Each chromosome is normally one
  block at 1 Mb.

Requests for one file and stage go through a single `curl -K` batch, so the
connection is reused. Every part must be HTTP 206 with
`Content-Range: bytes a-b/<pinned file_size>`. The script checks magic,
version 9, genome hg38, the presence of the 1 Mb resolution (found by unit
`BP` and binSize 1000000, not by position), the master-index entries, and that
chr1 sumCounts equals the pin. It then decodes every block. Each file costs
about 0.7-0.9 MB, about 80 MB in total. Whole files are 11-86 GB (4.3 TB for
the 94) and are never fetched. Byte totals are logged per file in
`download_summary.tsv`.

## Build (`build.sh`, `scripts/build_samples.py`, `scripts/hic.py`)

- For each chromosome, take the 1 Mb block list in index order (ascending
  blockNumber) and zlib-decompress each block.
- Type-1 (list of rows) blocks: emit records in stored row and record order.
- Type-2 (dense) blocks: emit row-major cells, skipping NaN / -32768 sentinels
  and zero cells, so every sample holds nonzero stored cells.
- Every value must be a finite integer in [0, 2^32). It is written as
  little-endian uint32.
- File-level exclusions, counted in `filtered/<id>/ingest_stats.json`:
  - any 1 Mb block stored with int16 counts (`useFloatContact == 0`);
  - a file whose largest count is <= 65535.
- `ingest_stats.json` also reports, per file and overall, the fraction of
  values above 65535, plus per-chromosome sample sizes.
- `hic.py selftest` checks the parser on synthetic input: header, master
  index, matrix metadata with a FRAG decoy, type-1 short/int16 and float/int32
  blocks, type-2 short and float blocks with sentinels and zeros, and rejection
  cases.

## Verify (`verify.sh`, `scripts/verify_samples.py`)

`verify_samples.py` has its own offset-based parser and does not import
`hic.py`. It re-derives every sample under the same policy and compares bytes,
sha256, value counts, min/max and the count of values above 65535. It also
rejects:

- stored zeros;
- samples with 10 or fewer distinct values;
- samples where one value fills 90% or more.

It then checks the floors (>= 10,000 values, median >= 1,000) and the manifest
`sample_count` / `total_size_bytes` against the realized output.

## Known limitations

- **Width.** Most cells are small. Only near-diagonal cells pass 65535: about
  1-1.5% of values in deep maps and fewer in maps near the threshold. Juicer
  stores these blocks as float32 precisely because the counts overflow int16.
  `ingest_stats.json` and the verify log report the exact fraction.
- **Small samples.** chr21 and chr22 give about 780-860 nonzero cells (fewer
  than 1,000). chr19 gives about 1,650. The median sample (about 9,000 values)
  is far above the floor.
- **Depth range.** chr1 sumCounts ranges from 5e7 to 4.7e8 across files, so the
  diagonal scale varies about 10x between biosamples. This is one regime (raw
  counts, same pipeline and binning), filtered to the deep band.

## Realized output (build 2026-12-16)

- 94 files kept (94 biosamples); 0 excluded for int16 blocks, 0 excluded as
  fitting uint16.
- 2,162 samples (94 x 23 chromosomes), 21,257,618 values, 85,030,472 bytes.
- Sample size: median 9,045 values, minimum 779; 182 samples (chr21/chr22 of
  each file) have fewer than 1,000 values.
- Values above 65535: 254,497 of 21,257,618 (1.20%); 2,156 of the 2,162
  samples hold at least one such value. Per-file fractions range from about
  0.9% to 2.8%.
