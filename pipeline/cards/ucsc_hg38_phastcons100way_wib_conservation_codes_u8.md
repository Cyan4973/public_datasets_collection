# UCSC Genome Browser hg38 phastCons100way (PHAST phastCons two-state phylo-HMM, 100-Vertebrate Multiz Alignment): Native 7-bit Wiggle-Binary (.wib) Per-Base Conserved-Element Posterior-Probability Codes, Contiguous Aligned Regions of chr15-chr22, UInt8

- Candidate id: `ucsc_hg38_phastcons100way_wib_conservation_codes_u8`
- Width: uint8
- Quantity: Per-base phastCons posterior probability that the base lies in a conserved element, stored as UCSC 7-bit wiggle-binary codes (0-127, scaled per 1024-base block by lowerLimit/dataRange in the wiggle table). The distribution is skewed: mode 0, long smooth runs, and a spike at 127. This is a different statistic and algorithm from phyloP's per-base p-values.
- Source: https://hgdownload.soe.ucsc.edu/goldenPath/hg38/phastCons100way/
- Resources: https://hgdownload.soe.ucsc.edu/gbdb/hg38/multiz100way/phastCons100way.wib, https://hgdownload.soe.ucsc.edu/goldenPath/hg38/database/phastCons100way.txt.gz, https://hgdownload.soe.ucsc.edu/goldenPath/hg38/database/phastCons100way.sql, https://hgdownload.soe.ucsc.edu/goldenPath/hg38/database/README.txt, https://genome.ucsc.edu/conditions.html
- License: UCSC free-use statement (no SPDX; 'freely usable for any purpose')
- License evidence: https://hgdownload.soe.ucsc.edu/goldenPath/hg38/database/README.txt
- License quote: All the files and tables in this directory are freely usable for any purpose.
- Natural record: One contiguous aligned region (a wigFix fixedStep section of at least 1,000 bases) of the phastCons100way track, the same natural-record rule as the accepted phyloP100way recipe. Each sample holds the decoded per-base uint8 codes of one region.
- Estimated samples: 3,000
- Estimated primary values: 520,000,000
- Estimated download bytes: 600,000,000
- Estimated primary bytes: 520,000,000
- Decode path: Download the pinned phastCons100way.txt.gz wiggle table (79.4 MB) and .sql. For chr15-chr22, compute byte ranges into phastCons100way.wib (2,944,992,024 bytes) from the rows' offset/count and range-fetch them with curl. In Python, validate each 1024-base block against its row (count, validCount; code 128 = no data). Group consecutive rows into contiguous span=1 regions of at least 1,000 bases and emit the native 0-127 codes as uint8. Reuse the accepted phyloP recipe's scripts/phylop_wib.py logic, which already parses the identical table schema.
- Novelty kind: new_quantity
- Measurement type: evolutionary_conservation_score
- Instrument line: phast_phastcons_100way_phylo_hmm
- Archive collection: hgdownload.soe.ucsc.edu
- Novelty evidence: novelty.py --url flags a same_path sibling: datasets/ucsc_hg38_phylop100way_wib_conservation_codes_u8 uses /gbdb/hg38/multiz100way/phyloP100way.wib. phastCons100way.wib is a separate file (2,944,992,024 vs 2,944,991,967 bytes) indexed by a separate table (phastCons100way.txt.gz). It comes from a different PHAST program: phastCons is a two-state phylo-HMM posterior, while phyloP gives per-site likelihood-ratio p-values. No phastCons entry exists in the registry, ledger or downstream (downstream has only phylop100way_wib_code_u8). The byte statistics differ visibly: phastCons sampled 58% code 0 with a geometric decay and a 127 spike.
- Homogeneity: One track, one table, one 7-bit wib encoding, one assembly (hg38) and one alignment (multiz100way). Use one series. Chromosomes chr15-chr22 avoid mixing in sex chromosomes or alts. Every block uses the same per-block scaling convention, matching the accepted phyloP precedent.
- Risks: (1) Highest risk: the judge may treat this as a sibling or source-column slice of the accepted phyloP family (same directory, archive, format and measurement_type evolutionary_conservation_score). The case for it is a different file, algorithm and distribution, but the judge could still screen it out. (2) Fill: about 58% code 0 in one 200 KB probe, which is under the 80% warning, though some regions may be more zero-heavy. (3) Per-block scaling makes the codes block-relative, which the phyloP precedent already accepted. (4) The skewed low-mode marginal could resemble PacBio IPD or threshold-crossing families, but its long smooth runs should separate it on autocorrelation and run features. (5) The phastCons100way/README.txt has no free-use sentence, so the grant rests on database/README.txt (the table directory) and conditions.html, which is the same basis as phyloP.
- Probe evidence: One-byte range GET with -L on phastCons100way.wib returned 206. HEAD on phastCons100way.txt.gz gave Content-Length 79,425,908, and on phastCons100way.wib 2,944,992,024. The .sql shows the standard wiggle schema (chrom, chromStart, span, count, offset, file, lowerLimit, dataRange, validCount, ...). A 200,001-byte range probe at offset 1.5e9 gave max 127, code 0 at 58.4%, codes 1-10 decaying geometrically, and code 127 at 0.9%. database/README.txt contains 'All the files and tables in this directory are freely usable for any purpose.'

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_8bit/scout.20261215_213531_695603.jsonl`).
