# ENCODE long-read RNA-seq (PacBio Sequel II) BAM CIGAR operation words uint32 development

## Outcome

Accepted `encode_lrrnaseq_sequel2_bam_cigar_op_word_u32`. Each value is one native BAM CIGAR operation word (`op_len << 4 | op`) of a spliced full-length-cDNA alignment. The alignments come from ENCODE long-read RNA-seq BAMs (PacBio Sequel II, GRCh38) produced by the ENCODE uniform pipeline: minimap2 2.15-r905 `-ax splice -uf --secondary=no -C5`, then TranscriptClean 2.0.2, then TALON 5.0 `label_reads`.

This is the first CIGAR or splice-structure family in the corpus, locally or downstream. The closest material already accepted:

- Other BAM record fields: `encode_rnaseq_star_bam_template_length_i32` (short-read STAR TLEN) and `bam_read_mapq_u8` (1000 Genomes MAPQ).
- Genomic feature coordinates: `ensembl_release113_gtf_exon_start_u32`.

None of these emits CIGAR words, exon lengths or intron lengths, so this is `new_quantity` rather than a new modality: ENCODE and BAM are known sources.

## Source and rights

- Source:
  - Two ENCODE portal searches, frozen once into `sources.tsv` by `discover.sh` / `scripts/select_files.py`.
  - The first is the long-read RNA-seq GRCh38 ENCODE Processing Pipeline alignments BAMs: 172 objects.
  - The second is every released long-read RNA-seq raw-data file (908 objects), used to determine each experiment's platform.
- Bytes: range-fetched from the anonymous public bucket `encode-public.s3.amazonaws.com`, using each file's unsigned `cloud_metadata.url`.
- Pinning: 84 ENCFF accessions with `file_size`, `md5sum` and S3 ETag. Every response must be HTTP 206 with `Content-Range` total equal to the pinned size and the pinned ETag. Each completed prefix is then fully decoded:
  - BGZF CRC32/ISIZE;
  - `BAM\1` magic;
  - `@HD SO:coordinate`;
  - `@PG minimap2 VN:2.15-r905`;
  - at least 1,000 records.
- Licence: ENCODE Data Use Policy for External Users (https://www.encodeproject.org/help/citing-encode/): "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions. This applies to all datasets, regardless of type or size." `download.sh` re-fetches the page and fails if the sentence is missing. The same basis backs seven accepted `encode_*` recipes.
- Safety: only CIGAR words are emitted. No read names, sequences, qualities, positions or tags. The raw prefixes stay in gitignored `.data/downloads/`.

## Shape and conversion

Each natural record is one labeled alignments BAM: one biological replicate of one experiment.

Selection:

- Keep experiments whose raw-data files are all `Pacific Biosciences Sequel II`. This drops the Sequel I and ONT experiments; 127 BAMs in 84 experiments remain.
- Keep one BAM per experiment: lowest biological replicate, then lowest accession.
- All 172 candidates share one analysis step and software set, so there are no version outliers.
- Coverage: 42 tissue, 29 cell-line, 9 in vitro differentiated, 2 primary-cell and 2 technical-sample (LRGASP) experiments.

Whole BAMs are 95-878 MB (29.6 GB in total), so each sample is the fixed leading 8 MiB (bytes 0-8,388,607) of compressed BGZF. This is a bounded prefix per file, following the `bam_read_mapq_u8` / `encode3_wgbs` precedents.

These TALON-labeled BAMs are coordinate-sorted within each contig, but the contig chunks come in a file-specific order. Prefixes therefore start on different chromosomes (chr17 ×11, chr9 ×7, chr15 ×7, chr19 ×6, …, chr1 ×2), which varies the gene content between samples.

Conversion:

- Inflate only complete BGZF blocks and drop the trailing cut block.
- Skip the header and the `n_ref` entries.
- Walk records until the first one cut by the prefix end, so no partial CIGAR is ever emitted.
- Keep records with FLAG lacking 0x4 whose reference is chr1-22, chrX or chrY.
- Write `cigar[n_cigar_op]` unchanged as LE uint32, in record order.
- The decoder handles `kSmN` + `CG:B,I` placeholders; none occurred.
- 70,033 records on ERCC/SIRV spike-ins, chrM, chrEBV, `*_random` and `chrUn_*` contigs were dropped. Zero unmapped, secondary or supplementary records were present.

The packed word is the specification's own typed field. Ordering by word value follows op length, with the op code as the low 4 bits. Packed native machine words have accepted precedent, for example the PET listmode event word, the rvint word and the DQ flag words.

## Accepted output

- Primary samples: 84, one per experiment, 0 excluded.
- Primary values: 48,914,916 uint32 CIGAR words, from 3,288,628 kept records.
- Primary bytes: 195,659,664.
- Sample sizes:
  - minimum 241,796 values (ENCFF099TJN, aorta);
  - median 559,860 values (upper middle; the gate reports 559,691, the mean of the two middle samples);
  - maximum 1,072,985 values (ENCFF437SYY, heart left ventricle).
- Aggregate op mix: M 50.23%, I 0.49%, D 0.55%, N 42.47%, S 6.27%.
- Per-sample ranges:
  - N 36.5-47.7%;
  - S 1.7-16.9%;
  - 2,147-9,514 distinct words;
  - 0.13-14.4% of words above 65,535.
- Word range: 16 (1M) to 13,600,403 (an N of 850,025 bp). Bits 24-31 are never set.
- Download kept: 704,729,775 bytes (84 × 8 MiB prefixes plus the policy page and headers), out of 29.6 GB of full BAMs.
- Aggregate SHA-256 over the samples in index order: `cf2aadbd3cafd1bd21f3bf97fcafd75b1d4dee7abf3d4e805a0d938ff0589ed4`.
- Strict v2: OK.
  - best_bf 14.569 (`zl.tokenize_numeric_sorted`), Transformer gap +0.02%.
  - Nearest family: `usgs_event_magnitude_f32`, at fdist 0.3154.
  - The redundant, sibling-clone and fill lists are empty.
  - Advisory interleave at lag 2 (ratio 0.329); see the Judge checks.

Known limits and documentation corrections:

- The recipe README overstates or misreports some ranges. It gives the sample range as "about 0.42-0.93 M" (actual 0.24-1.07 M) and the per-sample share of words above 65,535 as "3.5-13.8%" (actual 0.13-14.4%). The manifest description says "N = intron gaps up to several Mb", but the realized maximum is 850 kb; it is word values that reach several million. The numbers above are authoritative.
- The stream is motif-heavy: isoforms of one gene repeat whole exon/intron word tuples, so it compresses about 14.6x. The top byte is unused, because minimap2 splice alignments never produce introns of 1 Mb or more. Values still leave the u16 range in every sample, and uint32 is the native field width.

## Judge checks

- `gate.py`: passed, no warnings.
- `verify.sh`: I ran it myself and it passed in 62 s.
  - 84/84 samples were re-derived by an independent parser (gzip-member inflation, its own walker, BAI `bin == reg2bin(pos, pos + CIGAR ref span)` on every mapped record) and matched byte for byte and by sha256.
  - It also passed the floors, the cap and the manifest totals.
- `build.sh`: local only (no curl or http in the build or verify paths). The build log shows the selftest passing and 84 built, 0 excluded.
- Provenance: all 84 saved response headers carry the pinned ETag and the `Content-Range` total equal to the pinned `file_size`. There are 84 unique experiments and 84 unique accessions.
- Independent decode: my own stdlib decoder (zlib wbits=31 member walk) reproduced ENCFF660UTF, ENCFF437SYY and ENCFF925PCV byte for byte. On all 133,357 records of those three prefixes, the query-consuming CIGAR length (M+I+S) equals `l_seq`. This confirms the CIGAR offsets independently of verify's reference-span check.
- Sample bytes, checked with `struct` on five samples (minimum, quartiles, maximum):
  - only the ops M, I, D, N and S occur, with no zero-length ops;
  - M p50 105-135 bp, max about 8 kb;
  - N minimum 36-47 bp, p50 253-1,383 bp, p99 18-41 kb;
  - records read as real spliced alignments.
- Near-duplicates: none. All 84 sha256 values are distinct, and the highest 8-word shingle Jaccard between any two samples is 0.09.
- Low outlier: ENCFF660UTF, at 0.13% of words above 65,535, is a heart right-ventricle prefix of chr14:20.3-23.4 Mb ending at MYH6/MYH7. It holds long, highly expressed transcripts with short introns, which is natural.
- Interleave advisory: the lag-2 structure is the native M/N exon/intron alternation (op equality 0.847 at lag 2 vs 0.039 at lag 1). The stream is variable-length and self-tagged, with S, I and D interspersed, so there is no fixed-stride component tuple. Splitting it by op would be a selector-driven remap, which protocol rule 2 forbids. Verified false positive; kept as is.
- Licence: re-fetched the citing-encode page JSON live. The sentence and the clause "This applies to all datasets, regardless of type or size" are present. No credentials in any script.
- Novelty:
  - `novelty.py --terms` found no registry or downstream match. Local 'cigar' hits mention it only as a parse offset.
  - `--type`, `--instrument` and `--archive` returned 0 matches.
  - `novelty.py --url` crashes (ValueError 'Invalid IPv6 URL' from a malformed indexed URL), so I grepped manifests for `encodeproject` / `encode-public` by hand. The seven ENCODE recipes use different files and quantities.
