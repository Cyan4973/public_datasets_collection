# UCSC Genome Browser hg38 gc5Base Track: Native 7-bit Wiggle-Binary (.wib) Per-5-bp-Window GC-Percentage Codes (0/20/40/60/80/100% coded 0/25/50/76/101/127, 128 = no data), One Sample per Main Chromosome (chr1-22, X, Y), UInt8

- Candidate id: `ucsc_hg38_gc5base_wib_gc_percent_codes_u8`
- Width: uint8
- Quantity: GC content (percentage of G+C) of each consecutive 5-base window of the GRCh38 reference, as UCSC's pinned 7-bit wiggle code (lowerLimit 0, dataRange 100, 6 occupied levels)
- Source: https://hgdownload.soe.ucsc.edu/goldenPath/hg38/bigZips/
- Resources: https://hgdownload.soe.ucsc.edu/goldenPath/hg38/bigZips/hg38.gc5Base.wib, https://hgdownload.soe.ucsc.edu/goldenPath/hg38/bigZips/hg38.gc5Base.wig.gz, https://hgdownload.soe.ucsc.edu/goldenPath/hg38/bigZips/README.txt, https://genome.ucsc.edu/conditions.html
- License: LicenseRef-UCSC-Genome-Browser-free-use (same basis as accepted ucsc_hg38_phylop100way/phastcons100way recipes)
- License evidence: https://genome.ucsc.edu/conditions.html
- License quote: The sequence and annotation data displayed in the Genome Browser are freely available for any use
- Natural record: One main chromosome's complete gc5Base wiggle track: all wib blocks of that chromosome in genomic order (span 5 bp, 1024 codes per block)
- Estimated samples: 24
- Estimated primary values: 587,556,191
- Estimated download bytes: 602,000,000
- Estimated primary bytes: 587,556,191
- Decode path: curl hg38.gc5Base.wig.gz (11 MB, 605,224 rows: chrom, start, end, name, span=5, count=1024, offset, file, lowerLimit=0, dataRange=100, validCount, sumData, sumSquares) and hg38.gc5Base.wib (591 MB, resumable, or per-chromosome byte ranges because offsets are contiguous per chromosome: chr13 starts at 126,308,117 with 19.6M codes). Python stdlib: gzip and csv-style tab split. For each main-chromosome row in start order, read count bytes at offset from the wib and emit them as-is (7-bit codes 0-127, 128 = no-data hole kept or dropped per a stated missing-value policy). Inter-block gaps (assembly gaps with no row) are not emitted. This is the same wib/wiggle-table layout the accepted phyloP/phastCons recipes already parse.
- Novelty kind: new_quantity
- Measurement type: genomic_gc_content_track
- Instrument line: UCSC hgGcPercent 5-bp window GC% on GRCh38 reference sequence
- Archive collection: ucsc_genome_browser_bigzips
- Novelty evidence: novelty.py --url .../hg38/gc5Base/ matches only the two accepted UCSC conservation recipes (phyloP100way OK, phastCons100way STRONG; type evolutionary_conservation_score, archive ucsc_genome_browser_gbdb), which come from a different source file and quantity. No GC-content track exists at any width. The only 'GC content' vocabulary entry is bio_catalog_attributes (per-genome catalog scalars, 32/64-bit), and --type genomic_gc_content_track has no matches. The statistics differ from the existing 8-bit genomic families: a 6-level lattice (0/25/50/76/101/127) with isochore and CpG-island scale autocorrelation, versus 4-letter base symbols or continuous 0-127 conservation codes.
- Homogeneity: One file, one track, one encoding (span 5, lowerLimit 0, dataRange 100) across all 24 main chromosomes. Only alt, random and unplaced contigs are excluded (they carry patch sequence, per the bigZips README). Every sample is the same quantity at the same scale.
- Risks: (1) GC5 is a deterministic UCSC-computed function of the reference sequence. The judge may see it as derived from sequence (genome-base families exist), although it is a pinned UCSC artifact with a very different byte regime. (2) A third family from the UCSC hg38 archive, so the judge may weigh archive concentration. (3) Low entropy (6 levels plus holes), so it may compress strongly, which is good for originality but it must not collide with low-cardinality class maps under Strict v2. (4) Full main-chromosome scope gives about 588 MB primary. The builder may narrow to a coherent subset (e.g. chr1-22 or chr8-22) if the judge prefers about 100-200 MB, keeping at least 10-15 chromosome samples.
- Probe evidence: One-byte range GET with -L on hg38.gc5Base.wib returned 206. Directory listing shows hg38.gc5Base.wib 591M (2019-01-17) and hg38.gc5Base.wig.gz 11M. The full wig.gz (11 MB) was fetched and parsed: 605,224 rows, 587,556,191 codes on chr1-22,X,Y and 619,235,481 in total (chr21 8.0M, chr22 7.8M, chrX 31.0M). A 4 KB wib range at offset 1,000,000 held only the values {0,25,50,76,101,127}, confirming the 6-level 7-bit lattice. README.txt notes the gc5Base files include patch sequences. conditions.html carries the free-use statement.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_080936_132438.jsonl`).
