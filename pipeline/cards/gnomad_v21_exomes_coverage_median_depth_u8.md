# gnomAD v2.1 Exomes (125,748 Exomes, GRCh37, CC0): Per-Base Cohort Median Sequencing Coverage (coverage.summary 'median' column, integer reads, capped at 100) over Exome Capture Targets, One Chromosome Track per Sample, UInt8

- Candidate id: `gnomad_v21_exomes_coverage_median_depth_u8`
- Width: uint8
- Quantity: For each covered GRCh37 base in the exome call set, the integer median read depth across 125,748 exomes (published 'median' column, 0-100, capped at 100). Along a chromosome it forms smooth hill-shaped capture profiles over each target, with steps mostly 0 or ±1 and gaps between targets.
- Source: https://gnomad.broadinstitute.org/downloads#v2-coverage
- Resources: https://gnomad-public-us-east-1.s3.amazonaws.com/release/2.1/coverage/exomes/gnomad.exomes.coverage.summary.tsv.bgz
- License: CC0-1.0 (gnomAD primary data)
- License evidence: https://raw.githubusercontent.com/broadinstitute/gnomad-browser/main/browser/about/policies/terms.md
- License quote: The primary data from the gnomAD exomes and genomes are available free of restrictions under the Creative Commons Zero Public Domain Dedication. This means that you can use it for any purpose without legally having to give attribution.
- Natural record: One chromosome's per-base median-coverage track: all rows of that chromosome in file order (positions ascending). The file is chromosome-sorted.
- Estimated samples: 24
- Estimated primary values: 57,000,000
- Estimated download bytes: 1,688,344,712
- Estimated primary bytes: 57,000,000
- Decode path: Download the single 1,688,344,712 B .tsv.bgz with curl (resumable). Stdlib gzip/zlib reads it as concatenated BGZF members. Columns: chrom, pos, mean, median, over_1..over_100. Emit int(median) as uint8 per row, grouped by chrom; the pos column can go in an optional auxiliary series. If the pipeline byte cap is below 1.7 GB, take a contiguous chromosome prefix (e.g. chr1-chr9, about 45%) instead, located from BGZF offsets.
- Novelty kind: new_quantity
- Measurement type: sequencing_coverage_profile
- Instrument line: Illumina exome capture sequencing (gnomAD v2.1, 125,748 exomes, GRCh37), cohort per-base coverage summary
- Archive collection: gnomad_public_aws_open_data
- Novelty evidence: novelty.py --url on the object: same host only (gnomad_v41_exomes_allele_number_all_sites_u32 at 32 bit, a different file and quantity). Terms 'coverage.summary', 'median coverage', 'exome_coverage': no matches anywhere, downstream included. The closest vocabulary entries are sequencing_signal_track (ENCODE ATAC fold change, f32) and evolutionary_conservation_score (UCSC .wib u8). Neither is a read-depth coverage profile. No per-base coverage track exists at 8 bit.
- Homogeneity: One release, one cohort aggregate, one column, a single unit (median reads per base) with one 100 cap. Every chromosome track comes from the same pipeline. Should the X/Y tracks differ in regime (ploidy halves depth on X/Y in males), the builder can restrict to autosomes.
- Risks: (1) Thin-aggregate ratio: about 57 MB of u8 kept from a 1.69 GB text download (about 30:1). The absolute kept signal is large and no leaner public source of this column exists (v3/v4 coverage ships only as Hail tables). (2) Few, very large natural records (24 chromosome tracks); per-target records would fall below the 1,000-value median floor. (3) If the screener judges it the same 'read depth' family, it overlaps the gnomAD HGDP DP candidate above; that one is per-sample, this one is a cohort-median smooth profile. (4) Smooth integer random-walk series could sit near other smooth u8 rasters under Strict v2, though the cap at 100 plus the hill-and-gap layout is unusual.
- Probe evidence: The S3 listing shows release/2.1/coverage/exomes/gnomad.exomes.coverage.summary.tsv.bgz at 1,688,344,712 B, and range GETs return 206. The 200 KB prefix holds the header 'chrom pos mean median over_1 ... over_100'; the first row is chr1:12141. A 1 MB range at offset 800e6 (chr9:125.6 Mb) holds 34,065 rows: median range 0-100, 5.3% at the 100 cap, 1.7% zero, H0 6.46. Delta entropy is 1.44 (steps 0: 68%, ±1: 28%); zlib 0.316, lzma 0.262; 122 position gaps (target boundaries) in 34k rows; about 29.4 compressed bytes per row, so about 57M rows in the full file.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_045325_430236.jsonl`).
