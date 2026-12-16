# UCSC Genome Browser galGal3 (WUGSC Chicken Genome Assembly 2.1, PCAP): Per-Base Assembly Consensus Quality Scores (galGal3.quals.fa.gz, integer 0-97, 0 = gap/N), One Sample per Placed Autosome Record, UInt8

- Candidate id: `ucsc_galgal3_quals_assembly_consensus_quality_u8`
- Width: uint8
- Quantity: Per-base consensus quality of the draft chicken genome assembly as reported by the assembler: an integer Phred-like score from 1 to 97, capped at 97, with 0 at gap (N) positions. Values run along each chromosome in coordinate order.
- Source: https://hgdownload.soe.ucsc.edu/goldenPath/galGal3/bigZips/
- Resources: https://hgdownload.soe.ucsc.edu/goldenPath/galGal3/bigZips/galGal3.quals.fa.gz, https://hgdownload.soe.ucsc.edu/goldenPath/galGal3/bigZips/md5sum.txt, https://hgdownload.soe.ucsc.edu/goldenPath/galGal3/bigZips/README.txt, https://hgdownload.soe.ucsc.edu/goldenPath/galGal3/database/chromInfo.txt.gz
- License: UCSC/WUGSC free-use terms (freely downloadable, usable and repackageable with citation; redistribution must carry the notice)
- License evidence: https://hgdownload.soe.ucsc.edu/goldenPath/galGal3/bigZips/README.txt
- License quote: The Chicken sequence is made freely available to the community by the Genome Sequencing Center, Washington University School of Medicine, with the following understanding: 1. The data may be freely downloaded, used in analyses, and repackaged in databases. 2. Users are free to use the data in scientific papers analyzing these data if the providers of these data are properly cited ... 3. Any redistribution of the data should carry this notice.
- Natural record: One FASTA-style record (>chrN) of the quality file, i.e. one placed chromosome. Keep the 31 placed autosome records (chr1-chr28, chr32, chrE22C19W28_E50C23, chrE64). chrZ, chrW, chrM, chrUn_random and *_random are excluded to stay under the 1 GB cap (all 57 records total 1.10 G values; placed records total 1.033 G).
- Estimated samples: 31
- Estimated primary values: 957,966,592
- Estimated download bytes: 131,000,000
- Estimated primary bytes: 957,966,592
- Decode path: curl the 125 MB gzip (check md5 against md5sum.txt). Stream with Python gzip line by line: a header line '>chrN' starts a record, and the other lines are whitespace-separated decimal integers, int() each and check it is in 0..97. Write uint8 per record. Check each record's length against chromInfo.txt.gz sizes.
- Novelty kind: new_quantity
- Measurement type: assembly_consensus_quality
- Instrument line: WUGSC PCAP draft-assembly consensus quality (Sanger WGS)
- Archive collection: hgdownload.soe.ucsc.edu/goldenPath/bigZips
- Novelty evidence: novelty.py --terms quals.fa galGal3 assembly_quality and a grep of datasets/ and staging/ manifests for quals.fa/galGal3/bosTau4/canFam2 give no hits. Existing UCSC recipes (phyloP/phastCons/gc5Base wib, hg38) are other quantities from other files. The vocabulary has seq_quality_score (read-level FASTQ phred, MAPQ), genotype_call_quality and sequencing_coverage_profile, but no assembly consensus quality. Byte structure is distinct: about 84% of values sit at the 97 cap, with dips of about 10% change rate made of sparse multi-valued valleys (57/59/62/68 ...) and long 0 gap runs. That is run-heavy but not low-cardinality like the class maps.
- Homogeneity: One assembly (galGal3 / WUGSC 2.1), one assembler quality scale (PCAP, cap 97), and one unit for every record. Other UCSC quals assemblies (canFam2/monDom5/gasAcu1 cap 50, bosTau4/oryLat2 cap 90, panTro2 cap 99) use different lattices and caps, so they are deliberately not mixed in.
- Risks: (1) Strict v2: highly compressible, cap-dominated run-heavy series. It could land near a downstream run-heavy u8 family (e.g. gnomAD capped coverage or wib conservation codes), but the dip structure is a different process. (2) License: a project free-use notice rather than an SPDX license. It explicitly allows download, use and repackaging with citation, matching the UCSC free-use basis already accepted for the phyloP/phastCons recipes. (3) Only 31 samples, but they are very large natural chromosome records (median tens of millions of values). (4) Text-to-uint8 parsing of a decimal quality FASTA, where values are native integers 0-97.
- Probe evidence: One-byte range GET on galGal3.quals.fa.gz returns 206. The directory listing shows 125M (2009-06-09) plus md5sum.txt. chromInfo: 57 records totalling 1,100,480,441 bases. Placed non-random records total 1,032,828,554, and without chrZ/chrW 957,966,592. Parsed the first 1.5 MB of gzip: record '>chr1', 8.84 M values, integer range 0-97, 97 distinct values, 97 = 84% of non-gap, change rate 0.104. The README carries the WUGSC free-use terms quoted above.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_110006_142043.jsonl`).
