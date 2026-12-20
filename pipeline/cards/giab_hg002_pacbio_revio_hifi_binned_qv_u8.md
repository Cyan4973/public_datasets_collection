# GIAB HG002 PacBio Revio HiFi (2023-10, basecaller 5.0, NIST GIAB): Per-Base Binned Consensus Quality Values of Each Unaligned HiFi Read (hifi_reads.bam QUAL, 7-level Revio QV lattice 3/10/17/22/27/35/40), One Read per Sample, Fixed Prefix of Each of the 2 SMRT Cell BAMs, UInt8

- Candidate id: `giab_hg002_pacbio_revio_hifi_binned_qv_u8`
- Width: uint8
- Quantity: Per-base HiFi (CCS) consensus base quality value, Phred-scaled, quantized on-instrument to the 7-level Revio bin lattice {3,10,17,22,27,35,40}
- Source: https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/PacBio_HiFi-Revio_20231031/
- Resources: https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/PacBio_HiFi-Revio_20231031/HG002_PacBio-Revio_m84039_230928_213653_s3.hifi_reads.bam, https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/PacBio_HiFi-Revio_20231031/HG002_PacBio-Revio_m84039_231005_222902_s1.hifi_reads.bam, https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/PacBio_HiFi-Revio_20231031/README_HG002-PacBio-Revio.md, https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/PacBio_HiFi-Revio_20231031/checksums.md5
- License: NIST data license (public domain in US under 17 USC 105; redistribution and derivative works permitted with attribution); GIAB registry: no restrictions
- License evidence: https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data/AshkenazimTrio/HG002_NA24385_son/PacBio_HiFi-Revio_20231031/README_HG002-PacBio-Revio.md
- License quote: You may improve, modify, and create derivative works of the data or any portion of the data, and you may copy and distribute such modifications or works. Modified works should carry a notice stating that you changed the data ... Please explicitly acknowledge the National Institute of Standards and Technology as the source of the data
- Natural record: One unaligned HiFi read (BAM record) and its full QUAL array (median about 14.7 kb)
- Estimated samples: 33,000
- Estimated primary values: 497,000,000
- Estimated download bytes: 268,435,456
- Estimated primary bytes: 497,000,000
- Decode path: curl -r 0-(128 MiB-1) prefix of each of the 2 hifi_reads.bam files. Walk BGZF blocks (gzip members, BSIZE from the BC extra field), raw-inflate each with zlib (-15) and stop at the last complete block. Parse the BAM header and records with struct; QUAL is lseq bytes after seq. Skip records whose qual is 0xFF-filled and emit one uint8 file per read in file order. The pure-stdlib BAM parser already exists in the repository's BAM recipes. Ignore the kinetics tags (fi/ri/fp/rp).
- Novelty kind: new_content_same_modality
- Measurement type: seq_quality_score
- Instrument line: PacBio Revio HiFi (basecaller 5.0, on-instrument CCS, 7-level binned QV)
- Archive collection: ftp-trace.ncbi.nlm.nih.gov/giab (GIAB HG002 PacBio_HiFi-Revio_20231031)
- Novelty evidence: No binned-QV family exists. seq_quality_score at 8 bits covers only Illumina FASTQ Phred and BAM MAPQ. giab_hg002_pacbio_rsii_bax_deletion_qv_u8 is an RS II pulse-level DeletionQV from a different folder and instrument. hprc_revio_fiberseq_hifi_pulse_width_u8 is kinetics from the HPRC (not GIAB) Revio BAMs. The PacBio_HiFi-Revio_20231031 folder is not referenced in datasets/, staging/ or pipeline/. The regime is distinct: a 7-symbol non-contiguous lattice (3,10,17,22,27,35,40) dominated by Q40 (85%), H0 0.91 bits, change rate 0.23, i.e. short dips into lower bins at hard sequence contexts. This differs from Illumina's 40-level decay profile and from ONT's 90-level noisy profile.
- Homogeneity: Two SMRT Cells (m84039_230928 s3 and m84039_231005 s1) from the same Revio instrument, binding and sequencing kit, basecaller 5.0, sample and library prep. One quantity (QUAL) on one fixed 7-level lattice. Only unaligned hifi_reads.bam is used, never the aligned 48x BAMs (which would duplicate reads).
- Risks: This is low-information material (H0 about 0.9 bits). A judge may raise the near-degenerate concern seen with cricket batter runs, but here the volume is large (about 500 MB, reads of about 15 kb each) and the dips follow sequence context. Strict v2 could match it to a low-entropy flag family. The fixed BAM prefix takes the earliest reads of each cell. The BAM also carries kinetics, so the download-to-primary ratio is about 1.85 quality bytes per compressed byte.
- Probe evidence: Directory listing is live: hifi_reads.bam 37G and 41G, README 8.9K, checksums.md5. A 4 MiB range GET of the s3 BAM parsed to 501 complete records, @RG READTYPE=CCS BASECALLERVERSION=5.0 FRAMERATEHZ=100. Median read length is 14,731. Exactly 7 distinct QVs: 40 (6.61M), 35 (590k), 27 (190k), 22 (142k), 17 (117k), 10 (83k), 3 (30k). H0 0.91 bits, symbol change rate 0.23.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261220_063818_981166.jsonl`).
