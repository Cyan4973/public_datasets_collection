# ENCODE Hi-C intra-chromosomal 1 Mb contact counts uint32 development

## Outcome

Accepted `encode_hic_intrachrom_1mb_contact_counts_u32`. It holds the raw observed (normalization NONE) Hi-C contact counts of the chr1-22 and chrX intra-chromosomal 1 Mb matrices from 94 released ENCODE Processing Pipeline GRCh38 contact-matrix files (`.hic` v9, Juicer Tools 2.13.06). There is one file per biosample: the deepest one, kept only if its chr1 1 Mb sumCounts is at least 5e7.

This is the first chromatin-contact (proximity-ligation) family in the corpus. The existing ENCODE recipes are 1D genomic tracks:
- `encode_atac_fold_change_signal_f32`
- `encode_methylation_pct_u8`
- `encode_roadmap_chromhmm18_state_bins_u8`

This recipe holds sparse 2D read-pair contact counts between megabase bins. Novelty kind: new quantity from a known source.

## Source and rights

- Selection: an ENCODE portal search for released GRCh38 `.hic` contact matrices from the ENCODE Processing Pipeline returned 238 files.
- Explicit re-filtering kept 232. The rules: assay HiC, assay title in situ or intact Hi-C, and `*/inter_1.hic`. This dropped 6 dilution Hi-C files.
- Taking the largest file per biosample left 118 biosamples. The depth filter (chr1 1 Mb sumCounts ≥ 5e7) left 94: 77 intact and 17 in situ Hi-C. By class: 45 tissue, 27 cell line, 20 primary cell, 2 in vitro differentiated.
- Pins: `sources.tsv` pins accession, file_size, md5sum, S3 URL, version, footerPosition and chr1 1 Mb sumCounts for every file.
- Transport: `download.sh` requires HTTP 206 with a Content-Range total equal to the pinned file_size. It also checks magic, version 9, genome hg38, the master-index entries and the chr1 sumCounts pin.
- Data: range requests to the anonymous `encode-public` S3 bucket, 76,968,940 bytes fetched in total. The whole files are 11–86 GB, 4.3 TB in total, and are never fetched.
- License: ENCODE Data Use Policy for External Users. It says "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions. This applies to all datasets, regardless of type or size." `download.sh` re-fetches the page and fails if the sentence is missing. The same policy backs the three accepted ENCODE recipes.
- Access status: all 94 files are `released`, and none carries a restricted or controlled-access flag.
- Personal data: none. At 1 Mb the payload is aggregate contact frequency, with no reads or genotypes.

## Shape and conversion

Each natural record is one chromosome's complete intra-chromosomal 1 Mb matrix from one `.hic` file, i.e. the `i_i` master-index entry.

- The 1 Mb resolution is located by unit `BP` and `binSize == 1000000`, then cross-checked against `resIdx`.
- Each chromosome is a single zlib type-1 (list-of-rows) block with float32 counts. No int16 or dense blocks occurred.
- Nonzero upper-triangle cells are emitted in native row and record order: row y holds columns 0..y and ends with the diagonal.
- Every value is checked to be a finite non-negative integer and written unchanged as little-endian uint32.
- Coordinates, normalization and expected vectors, inter-chromosomal matrices, chrY and chrM, and other resolutions are not emitted.

The counts span about 10x in depth across biosamples. In three in situ files (ENCFF127IEP, ENCFF442WWE, ENCFF499YZQ), off-diagonal cells in bins that the other 91 files omit are populated: chr1 centromere bins 126–142, chr19 bins 25–26 and the chr22 p-arm bins 0–14. Those samples are slightly longer, e.g. chr1 has 30,972 cells instead of about 27,028. The extra values are ordinary counts within the normal range.

## Accepted output

- Pinned files: 94; kept: 94 (0 excluded for int16 blocks, 0 excluded as fitting u16)
- Primary samples: 2,162 (94 × 23 chromosomes)
- Primary values: 21,257,618
- Primary bytes: 85,030,472
- Median sample: 9,045 values; minimum 779; maximum 30,972
- Samples below 1,000 values: 182 (chr21 and chr22 of 91 files)
- Values above 65,535: 254,497 (1.197%). Per file the fraction runs from 0.23% to 2.76% (median 1.23%); 12 files fall below 0.9%. 2,156 of the 2,162 samples contain at least one such value.
- Value range: 1 to 2,924,526. The highest nonzero byte is byte0 for 19.1% of values, byte1 for 79.7%, byte2 for 1.20% and byte3 for none.
- Aggregate SHA-256 of the samples concatenated in sample_path order: `8d78f57af0203fbb4b4ac33db1f8d37951447502018d3dcfba92bb307435a996`
- Strict v2: OK. The nearest family is `wikimedia_pageviews_daily_u32` (fdist 0.281, d_bf 0.048, c_top3 0.069, gap -2.17% vs -2.08%). There were no redundant series, no sibling clones, no fill warnings and no interleave warnings.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passed with no warnings.
- **verify.sh:** I ran it myself and it passed. Its offset-based parser does not import `hic.py` and re-derives every sample byte for byte, checking sha256, min/max, the >65535 count, degeneracy, the floors and the manifest totals.
- **Local-only build:** `build.sh` and `verify.sh` contain no network calls.
- **Independent decode:** my own stdlib struct/zlib decoder, which does not use `hic.py`, reproduced 309 sampled samples byte-identically.
- **Completeness:** in every checked sample, the float32 `sumCounts` Juicer stores in the matrix metadata equals 2·(upper-triangle sum) − (diagonal sum), to a relative error of 5.8e-8 or better. No cell or block is missing.
- **Width:** every file has at least 512 values above 65,535 and a maximum of at least 83,805. The source stores these blocks as float32 because the counts overflow int16, so uint32 is the minimal honest integer width. The top byte is never used. That weakness is accepted, as with other count families that only partly use the upper bytes.
- **Diversity:** there are no duplicate sample hashes. Accessions, md5 sums, experiments and biosamples are all unique (94 each). The chr1 log correlation between different cell types is 0.82–0.90, and only 0.17% of positions hold equal values, so samples are not near-duplicates.
- **Rights:** I read the stored policy text and probed the ENCODE search API: all 94 files are released and none is restricted. No credentials appear in any script.
- **Novelty:** `novelty.py` checks by URL, terms, type, instrument and archive, plus the vocabulary, found no Hi-C or contact-matrix family locally, in the registry, in the ledger or downstream.
- **README inaccuracies, non-blocking:** the README's "Realized output" gives per-file >65535 fractions as "about 0.9% to 2.8%"; the realized range is 0.23–2.76%. It also does not mention the three files with populated centromeric and acrocentric bins described above. The exact figures are recorded in this report.
