# GIAB HG002 UCSC Ultra-Long Oxford Nanopore PromethION (FLO-PRO002 R9.4.1, SQK-LSK109, Guppy flip-flop; NIST/UCSC, CC0): Per-Base Phred Quality Scores of Each Basecalled Read (FASTQ, Phred+33 decoded), One Read per Sample, Fixed Prefix of Each of the 3 Flowcell FASTQs, UInt8

- Candidate id: `giab_hg002_ucsc_promethion_ont_read_phred_u8`
- Width: uint8
- Quantity: Per-base basecaller quality score (Phred, integer 1..90 as emitted by Guppy flip-flop), in read order
- Source: https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/UCSC_Ultralong_OxfordNanopore_Promethion/
- Resources: https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/UCSC_Ultralong_OxfordNanopore_Promethion/GM24385_1.fastq.gz, https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/UCSC_Ultralong_OxfordNanopore_Promethion/GM24385_2.fastq.gz, https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/UCSC_Ultralong_OxfordNanopore_Promethion/GM24385_3.fastq.gz, https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/UCSC_Ultralong_OxfordNanopore_Promethion/README_ONT-UL_UCSC_HG002.md, https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/UCSC_Ultralong_OxfordNanopore_Promethion/HG002_ONT-UL_UCSC_20200508_metadata.csv
- License: CC0-1.0 (NIST data, 17 USC 105)
- License evidence: https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/UCSC_Ultralong_OxfordNanopore_Promethion/README_ONT-UL_UCSC_HG002.md
- License quote: Licenses/restrictions placed on the data, or limitations of reuse: CC0, full NIST data use policy at the end of this document ... Pursuant to title 17 United States Code Section 105, works of NIST employees are not subject to copyright protection in the United States.
- Natural record: One basecalled nanopore read (FASTQ record) and its full quality string. Keep reads of 1,000 bases or more; ultra-long library N50 is 43-49 kb.
- Estimated samples: 30,000
- Estimated primary values: 550,000,000
- Estimated download bytes: 603,979,776
- Estimated primary bytes: 550,000,000
- Decode path: curl -r 0-(192 MiB-1) prefix of each of the 3 fastq.gz files (gzip single stream). Decode with zlib.decompressobj(31) over the truncated stream and drop the trailing partial record. Parse 4-line records, check len(qual)==len(seq), and emit bytes(q-33) as uint8, one file per read of 1,000 bases or more, in file order. Pure stdlib.
- Novelty kind: new_content_same_modality
- Measurement type: seq_quality_score
- Instrument line: ONT PromethION R9.4.1 (FLO-PRO002, SQK-LSK109) Guppy flip-flop basecaller
- Archive collection: ftp-trace.ncbi.nlm.nih.gov/giab (GIAB HG002 UCSC_Ultralong_OxfordNanopore_Promethion)
- Novelty evidence: seq_quality_score at 8 bits holds only ena_fastq_quality_phred (Illumina 150 bp, SRR2584863, one sample per cycle) and bam_read_mapq_u8 (mapping quality), plus downstream fastq_phred_u8. No ONT per-base quality family exists. The HPRC ONT recipes take ML modification probabilities and read lengths from different (HPRC) files. novelty.py --terms nanopore/dorado lists only those. The UCSC_Ultralong folder is not referenced in datasets/, staging/ or pipeline/. The statistics differ strongly from Illumina: 90 distinct values 1..90, H0 5.9 bits, heavy mass at Q1 and at the Q90 ceiling, and long autocorrelated reads, whereas Illumina has fewer, binned levels and a 3' decay.
- Homogeneity: Three flowcells (PAD29338, PAD28937, PAD28926), all PromethION FLO-PRO002 with SQK-LSK109, prepared the same day from one library and basecalled with the same Guppy flip-flop config (dna_r9.4.1_450bps_flipflop). That is one instrument, chemistry and basecaller, so one regime. Use only the UCSC folder; do not mix in the GIAB guppy-3.4.5 combined file, which merges 2017-2019 MinION runs with mixed kits.
- Risks: The FASTQ mixes pass and fail reads (the 3 MB probe showed a short-read share near the start). The ≥1,000-base filter handles the floor but should be documented as a selection rule. The fixed gzip prefix gives the reads from the early part of each run. High entropy (H0 about 5.9) means modest compressibility, so Strict v2 could pair it with a noisy u8 family, though its histogram (spikes at 1 and 90) is unusual. Note the Q90 ceiling in the README so the judge does not suspect corruption.
- Probe evidence: Directory listing is live: GM24385_1/2/3.fastq.gz are 27G/73G/59G and the README is 9.5K. A 3 MiB range GET of GM24385_1.fastq.gz decoded to 5.76 MB text and 334 complete records (sampleid GM24185_1, start_time 2019-01-26). Quality values span 1..90 with 90 distinct values, H0 5.92 bits; most common are 1 (288k), 90 (86k), 2, 3, 4. The metadata csv confirms 3 flowcells, FLO-PRO002, SQK-LSK109, guppy flip-flop config.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261220_063818_981166.jsonl`).
