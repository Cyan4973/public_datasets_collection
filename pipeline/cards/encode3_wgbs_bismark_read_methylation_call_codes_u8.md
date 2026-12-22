# ENCODE3 Whole-Genome Bisulfite Sequencing Alignments (ENCODE portal, Bismark v0.15.0 + Bowtie1, GRCh38, unsorted read order): Per-Base Bismark Methylation Call String (BAM XM:Z tag: '.' non-cytosine, z/Z unmethylated/methylated CpG, x/X CHG, h/H CHH, u/U unknown context) of Every Aligned Read, Read Order, One Experiment's Alignment BAM per Sample (fixed BGZF prefix), all 112 GRCh38 ENCODE3 WGBS Experiments, UInt8

- Candidate id: `encode3_wgbs_bismark_read_methylation_call_codes_u8`
- Width: uint8
- Quantity: Per-base bisulfite methylation call and sequence-context code along each aligned read (Bismark XM), as stored ASCII bytes
- Source: https://www.encodeproject.org/search/?type=File&assay_title=WGBS&file_format=bam&analyses.pipeline_award_rfas=ENCODE3
- Resources: https://www.encodeproject.org/files/ENCFF605YXD/@@download/ENCFF605YXD.bam, https://www.encodeproject.org/files/ENCFF705LNO/@@download/ENCFF705LNO.bam, https://www.encodeproject.org/search/?type=File&assay_title=WGBS&file_format=bam&status=released&analyses.pipeline_award_rfas=ENCODE3&assembly=GRCh38&limit=all&format=json
- License: ENCODE data: free use without restrictions (ENCODE data use policy), the same basis as the accepted encode_methylation_pct_u8 and encode_rnaseq_star_bam_template_length_i32.
- License evidence: https://www.encodeproject.org/help/citing-encode/
- License quote: External data users may freely download, analyze and publish results based on any ENCODE data without restrictions
- Natural record: One ENCODE3 WGBS experiment's alignment BAM: a run-level read stream in native unsorted (Bismark output) order. Each sample is the concatenated XM strings of the reads in a fixed 2 MB BGZF prefix (about 1M values), following the accepted bam_read_mapq_u8 and encode_rnaseq template-length per-file read-stream precedent. Take one BAM per experiment (112 GRCh38 experiments; 203 BAMs in total).
- Estimated samples: 112
- Estimated primary values: 112,000,000
- Estimated download bytes: 230,000,000
- Estimated primary bytes: 112,000,000
- Decode path: curl -L -r 0-2097151 on each @@download BAM URL (ENCODE redirects to S3). In stdlib Python: walk the BGZF blocks with zlib (wbits -15), parse the BAM header and refs, then for each complete record compute the aux offset (32 + l_read_name + 4*n_cigar + (l_seq+1)/2 + l_seq) and find the 'XMZ' tag. Append its bytes up to NUL. Drop the partial final record. Check that @PG ID:Bismark VN:v0.15.0 is present and that the code alphabet is a subset of '.zZxXhHuU'.
- Novelty kind: new_quantity
- Measurement type: bisulfite_read_methylation_call_codes
- Instrument line: Illumina WGBS, Bismark v0.15.0/Bowtie1 (ENCODE3 uniform pipeline)
- Archive collection: ENCODE portal ENCODE3 WGBS alignments (encodeproject.org)
- Novelty evidence: novelty.py --terms bismark / 'call string' / ENCFF605YXD returns no match. The ENCODE methylation family in the corpus, encode_methylation_pct_u8, is a per-CpG aggregate percentage from a bed file. This is the raw per-read, per-base call/context code from the alignment BAMs, a different file type and quantity. --type bisulfite_read_methylation_call_codes returns 0. The u8 base_modification_probability families (ONT ML tags) are continuous probabilities, not a context/call alphabet.
- Homogeneity: Every probed BAM has the identical pipeline (@HD SO:unsorted; @PG Bismark v0.15.0 --bowtie1 -n 1 -l 28 --multi 2), single-end reads of about 100 bp, and the GRCh38 assembly only (mm10 BAMs excluded). Exclude ENCODE4 gemBS BAMs, which have no XM tag. Code frequencies were nearly identical across 4 experiments ('.' about 83%, h about 13%, x about 4%, CpG z/Z 0.6%).
- Risks: (1) Fill: '.' is about 83%, so a fill warning is likely (advisory). (2) A short read's XM string (about 100 values) is below the 1,000-value median floor if one read were the record. The sample is framed as a per-run read stream (prefix), which has accepted precedent but could be challenged. (3) Strict v2 is unmeasured (H0 about 0.87 bits, zlib about 7x). (4) Some may object that these are ASCII categorical codes. They are the native stored per-base calls with ordinal meaning (methylated/unmethylated per context). (5) The ENCODE downloads redirect to S3. Range requests worked through the redirect.
- Probe evidence: Range GET 0-1,500,000 of ENCFF605YXD.bam returned @PG ID:Bismark VN:v0.15.0. 14,641 records yielded 732,999 XM codes: '.' 608,210, h 90,904, x 22,447, H 5,589, Z 2,757, X 1,696, z 1,396; H0 0.872 bits, zlib ratio 7.05. 400 KB prefixes of ENCFF705LNO, ENCFF272PBZ and ENCFF308URY each showed SO:unsorted, Bismark v0.15.0, about 2,600 reads (mostly 100 bp) and the same code mix. The ENCODE search gave 494 ENCODE3 WGBS BAMs (203 GRCh38 across 112 experiments, 128 MB-391 GB). An ENCODE4 BAM (ENCFF166UDF, gem-mapper/gemBS) has no XM tag, so it is excluded. The license quote was fetched live from citing-encode.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_8bit/scout.20261221_155508_270074.jsonl`).
