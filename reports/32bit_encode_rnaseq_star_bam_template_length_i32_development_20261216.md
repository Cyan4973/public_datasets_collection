# ENCODE STAR RNA-seq BAM template length (TLEN) int32 development

## Outcome

`encode_rnaseq_star_bam_template_length_i32` is accepted. It is the first observed-template-length (BAM TLEN) family in the corpus, at any width. It differs from the accepted `bam_read_mapq_u8`, which is 8-bit mapping quality from 1000 Genomes BAMs: that is a different field, from a different source and a different assay.

The related `encode_atac_grch38_bam_template_length_i16` was rejected as a Strict v2 clone of a CNC vibration family. It came from ATAC BAMs, narrowed to int16. The RNA-seq material here keeps the native int32 width, and its spliced pairs produce a heavy long tail. Strict v2 measured it STRONG.

## Source and rights

- **Source:** every file returned by the ENCODE portal search for released ENCODE Processing Pipeline alignments with these filters: GRCh38, GENCODE V29, total RNA-seq, paired-ended, mapped_read_length 101, biosample classification cell line.
- **Pinned set:** 109 BAMs, frozen in `sources.tsv` on 2026-12-16 with accession, experiment, biosample, file_size, md5sum, S3 ETag and URL.
  - They come from 38 experiments and 27 cell lines. A549 supplies 55 files (the dexamethasone time series).
  - All 109 are STAR 2.5.1b `*_genome.bam` files, coordinate-sorted.
- **Access:** anonymous HTTPS byte ranges on the public `encode-public` S3 bucket (AWS Open Data). Every response must be HTTP 206, with a Content-Range total equal to the pinned file_size and the pinned ETag.
- **License:** the ENCODE Data Use Policy for External Users: "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions. This applies to all datasets, regardless of type or size".
  - `download.sh` re-fetches the citing-encode page JSON and fails if that sentence is absent.
  - The same basis backs the accepted `encode_hic_intrachrom_1mb_contact_counts_u32`, `encode_atac_fold_change_signal_f32` and `encode_roadmap_chromhmm18_state_bins_u8`.
- **Safety:** only the integer TLEN is emitted, from established cell lines. No read names, sequences, qualities, positions or tags leave the recipe.

## Shape and conversion

ENCODE publishes no `.bai` index. For each BAM, `download.sh` therefore does three things:

1. It fetches the 256 KiB header and checks `@HD SO:coordinate`, `@PG STAR_2.5.1b` with both 1,000,000 gap limits, and the GRCh38 chromosome lengths.
2. It locates 8 fixed loci by byte-range bisection: chr1:10M, chr3:50M, chr5:140M, chr7:100M, chr11:65M, chr12:6M, chr17:40M and chr19:1M. This took 11,354 probes in total; each probe is deleted once its key is logged.
3. It fetches one 2 MiB window per locus.

The build then decodes each window:

1. It inflates the complete BGZF blocks, with CRC32 and ISIZE checked.
2. It syncs onto a record boundary, requiring 64 consecutive records to pass strict checks (bin == reg2bin, @SQ bounds, coordinate order).
3. It walks every later record with the same checks; any failure is fatal.
4. It skips records before the locus start.
5. It keeps records that are paired (0x1) and neither unmapped (0x4) nor mate-unmapped (0x8).

Secondary alignments stay in native order (1.1–4.5% of values). TLEN is copied unchanged as little-endian int32.

The loci run in ascending refID order, and the window byte offsets are non-overlapping and ascending. Each sample is therefore an ordered subsequence of the native coordinate-sorted alignment stream of one BAM: a bounded subset of one natural record under protocol rule 7. It is not a concatenation of separate records, and every window alone holds 18k–50k kept values.

## Accepted output

- Pinned BAMs: 109. Built: 109. Excluded: 0.
- Download: 2,422,046,720 bytes fetched, 1,858,842,776 bytes stored (the whole BAMs total 1.66 TB).
- Primary samples: 109 (one per BAM).
- Primary values: 30,050,668.
- Primary bytes: 120,202,672.
- Sample size: minimum 148,852 values, median 322,762, maximum 366,415.
- Value range: −1,099,204 to +1,588,454.
- Zero TLEN: 0.0% in every sample.
- Top value per sample: at most 0.82%.
- |TLEN| > 32767: 0.42–4.26% per sample (median 1.45%, overall 1.51%).
- Distinct values per sample: 4,539–25,393.
- Aggregate SHA-256 of all samples, concatenated in accession order: `797ecbb91bbf659cf9539b718fffe7f18140d107758e75be36d3adb0f1cc2472`.
- Strict v2: STRONG. best_bf is 2.90 and gap_pct is −4.31%. The nearest family is `nasa_sdo_aia_synoptic_i32`, at fdist 0.47, d_bf 0.30 and c_top3 0.31. The redundant, sibling, fill and interleave lists are all empty.

## Judge checks

- **Gate:** I ran `gate.py` myself: PASS, no warnings.
- **verify.sh:** I ran it myself: exit 0, `verify ok samples=109 primary_values=30050668 primary_bytes=120202672 median_values=322762 excluded=0`.
  - The verifier is independent of `bamtlen.py`: it inflates gzip members with wbits=31, parses the header itself, and re-finds sync offsets that must equal the recorded ones. It compares every sample byte for byte and by sha256, and checks the manifest totals.
- **build.sh:** confirmed it uses only local files.
- **Download provenance:** the download log is newer than both fetch scripts and records 109 ok, 0 excluded.
- **Bytes, distributions:** I inspected 5 samples (H7, SJSA1, three A549) with stdlib `array('i')`: |TLEN| p50 241–433, p99 25k–49k, about 50.8% positive.
- **Bytes, width:** the upper 16 bits take about 23–30 distinct values beyond sign extension. This is native int32 that genuinely leaves the int16 range, not a widening.
- **Bytes, raw records:** I decoded the H7 chr1:10M window directly with `struct`. The runs of identical TLEN carry distinct read names: unmarked PCR duplicates in native order, not parser repeats.
- **Near-duplicates:** lzma cross-sample concatenation gain is 0.6–2.2%, and all 109 sha256 values are unique.
- **Per-locus balance:** median kept count is 37.6k–42.0k per locus, the secondary share is at most 10.6% per locus, and no window crosses a chromosome.
- **Rights:** I read the stored citing-encode JSON. The policy sentence and the "all datasets, regardless of type or size" clause are both present. A grep for credentials found nothing.
- **Novelty:** `novelty.py` URL, term, type, instrument and archive queries and `--vocabulary` found no TLEN or insert-size family locally, downstream or in the ledger.
- **Documentation (not blocking):** the README says "about 1-2%" exceed |32767| and that the tail runs up to about ±1,000,000. Realized values are 0.4–4.3% (median 1.45%) and up to +1,588,454; TLEN adds the read span and in-read introns to the mate gap. The realized-output paragraph gives the correct range.
