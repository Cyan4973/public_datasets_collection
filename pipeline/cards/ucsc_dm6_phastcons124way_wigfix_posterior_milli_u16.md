# UCSC Genome Browser dm6 phastCons124way (PHAST phastCons Two-State Phylo-HMM on the 124-Insect Multiz Alignment): Per-Base Conserved-Element Posterior Probability from the Native 3-Decimal wigFix Text, Exact Milli Lattice 0..1000 as UInt16, One Contiguous fixedStep Aligned Section per Sample

- Candidate id: `ucsc_dm6_phastcons124way_wigfix_posterior_milli_u16`
- Width: uint16
- Quantity: phastCons posterior probability that a base lies in a conserved element, x 1000 (exact from the 3-decimal wigFix)
- Source: https://hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way/
- Resources: https://hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way/dm6.124way.phastCons/chr2L.phastCons124way.wigFix.gz, https://hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way/dm6.124way.phastCons/chr2R.phastCons124way.wigFix.gz, https://hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way/dm6.124way.phastCons/chr3L.phastCons124way.wigFix.gz, https://hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way/dm6.124way.phastCons/chr3R.phastCons124way.wigFix.gz, https://hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way/dm6.124way.phastCons/chr4.phastCons124way.wigFix.gz, https://hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way/dm6.124way.phastCons/chrX.phastCons124way.wigFix.gz, https://hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way/dm6.124way.phastCons/chrY.phastCons124way.wigFix.gz, https://hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way/README.txt
- License: UCSC Genome Browser free-use statement (no SPDX; same basis as the accepted ucsc_hg38_phastcons100way_wib_conservation_codes_u8)
- License evidence: https://hgdownload.soe.ucsc.edu/goldenPath/dm6/phastCons124way/README.txt
- License quote: All the files in this directory are freely available for public use.
- Natural record: One contiguous wigFix fixedStep aligned section of at least 1,000 bases on the 7 main dm6 chromosomes, the same unit as the accepted hg38 phastCons recipe.
- Estimated samples: 4,000
- Estimated primary values: 135,000,000
- Estimated download bytes: 118,400,000
- Estimated primary bytes: 270,000,000
- Decode path: curl the seven wigFix.gz files. Python gzip, line parse: a 'fixedStep' line starts a new section; each value has 3 decimals in 0.000..1.000 and converts exactly to an int 0..1000 by removing the decimal point. Pack as uint16 with array('H'). Pure stdlib.
- Novelty kind: new_source
- Measurement type: evolutionary_conservation_score
- Instrument line: PHAST phastCons two-state phylo-HMM on UCSC multiz124way insect whole-genome alignment (dm6)
- Archive collection: hgdownload.soe.ucsc.edu/goldenPath/dm6
- Novelty evidence: There is no 16-bit conservation family. This is a different quantity from the phyloP candidate (an HMM posterior, not a p-value score); the hg38 phyloP/phastCons pair was accepted at 8 bits on that basis, with phastCons rated STRONG. The source is new (dm6 124-way, wigFix exact milli lattice vs hg38 7-bit .wib codes). novelty.py: no dm6/phastCons124way matches.
- Homogeneity: One alignment, one phastCons model run, one 0.001 lattice, main chromosomes only. The probes show exactly 1001 distinct levels, strongly bimodal: chr4 head has '1.000' at 28.8% and '0.000' at 15.9%; chr3R head has 11.4% and 8.6%. Transitions are smooth and runs heavy (lag-1 repeat 24-33%).
- Risks: (1) Only 1001 levels (about 10 bits), so a judge may question width honesty. Values above 255 are a large share (the whole upper half of the range plus the 1000 mode), unlike the hollow DMSP/UVIS cases, but this is weaker than phyloP. (2) It shares the source tree and alignment with the phyloP candidate; if only one is wanted, prefer phyloP. (3) Strict v2: a bimodal, run-heavy piecewise-smooth lattice. Its 8-bit counterpart was STRONG, but at 16 bits it could sit near other run-heavy low-cardinality u16 families.
- Probe evidence: Directory listing: chr2L 21M, chr2R 21M, chr3L 24M, chr3R 27M, chr4 1.3M, chrX 22M, chrY 1.9M (2018-12-20). Range GET 0-65535 of chr4 and 0-200000 of chr3R, decompressed: 58,957 and 166,416 values, exactly 1001 distinct, min 0, max 1000, 67 fixedStep sections in the first 166k values of chr3R. README free-use sentence verified.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_16bit/scout.20261221_061204_522235.jsonl`).
