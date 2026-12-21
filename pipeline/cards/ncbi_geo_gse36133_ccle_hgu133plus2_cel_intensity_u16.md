# NCBI GEO GSE36133 (Cancer Cell Line Encyclopedia, Broad/Novartis): Affymetrix GeneChip HG-U133 Plus 2.0 Raw CEL v4 (GCOS) Per-Feature Probe Intensities (75th-Percentile Pixel of a 16-bit GeneChip Scanner 3000 Image, Exact Integers 0..65535), Full 1164x1164 Feature Grid in Native Row-Major Chip Order, One Cell-Line Array per Sample, UInt16

- Candidate id: `ncbi_geo_gse36133_ccle_hgu133plus2_cel_intensity_u16`
- Width: uint16
- Quantity: Per-feature (25-mer probe cell) scanner intensity: the 75th percentile of the cell's interior pixels, Percentile:75 / CellMargin:2 algorithm
- Source: https://ftp.ncbi.nlm.nih.gov/geo/series/GSE36nnn/GSE36133/suppl/
- Resources: https://ftp.ncbi.nlm.nih.gov/geo/series/GSE36nnn/GSE36133/suppl/filelist.txt, https://ftp.ncbi.nlm.nih.gov/geo/samples/GSM886nnn/GSM886835/suppl/GSM886835.CEL.gz, https://ftp.ncbi.nlm.nih.gov/geo/samples/GSM887nnn/GSM887434/suppl/GSM887434.CEL.gz, https://ftp.ncbi.nlm.nih.gov/README.ftp
- License: NCBI GEO public data, LicenseRef-NCBI-Public-Data (same basis as the accepted ncbi_geo_gpl5423_scanarray_cdna_scan_u16 and ncbi_geo_mm285_methylation_idat_mean_u16)
- License evidence: https://ftp.ncbi.nlm.nih.gov/README.ftp
- License quote: NOTE: ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG SCIENTIFIC COMMUNITIES. THESE SERVERS ARE INTENTIONALLY PUBLIC.
- Natural record: One CEL file = one cell-line hybridization: 1,354,896 feature intensities (1164x1164) in native CEL row-major order. Take about 100 GCOS-v4 arrays spaced evenly across the 917 GSMs; the Calvin-format files are skipped.
- Estimated samples: 100
- Estimated primary values: 135,489,600
- Estimated download bytes: 506,000,000
- Estimated primary bytes: 270,979,200
- Decode path: Per-GSM curl of GSMxxxxxx.CEL.gz (sizes pinned from filelist.txt). Python gzip, then struct: CEL v4 header <6i (magic 64, version 4, cols, rows, ncells, header_len), header text, then int32-length algorithm and algorithm-parameter strings, then <4i (cell_margin, n_outliers, n_masked, n_subgrids), then ncells records of <ffh (mean float32, stdev float32, npixels int16). Keep the mean, assert it is an integer in 0..65535 and that cols=rows=1164, and pack as uint16. Drop files whose magic is ';' (Calvin/AGCC, ~20% of the series) for homogeneity. Pure stdlib.
- Novelty kind: new_source
- Measurement type: microarray_probe_intensity
- Instrument line: affymetrix_genechip_scanner_3000_gcos_cel_v4_hg_u133_plus_2
- Archive collection: ncbi_geo_ftp
- Novelty evidence: No Affymetrix CEL / GeneChip probe-intensity family anywhere in the corpus (novelty.py --terms affymetrix only finds the derived ASCAT copy-number u8; GSE36133/CCLE/HG-U133: no matches). The same measurement type at 16 bits is the Illumina Infinium MM285 IDAT bead-type mean (bead arrays, address-ordered). This is a different platform: in-situ photolithographic 25-mer arrays, the GeneChip Scanner 3000, and a spatial chip-order grid with PM/MM row alternation, checkerboard border controls and 1164-period structure. Instrument line and source are new.
- Homogeneity: One series, one array type (HG-U133_Plus_2, 1164x1164), one software and file format (GCOS CEL v4, Percentile:75, CellMargin:2, AlgVersion 6.0), one scanner family, cell-line RNA only. Calvin-format CELs in the same series are excluded. A 17-point header probe across the series found 14 of 17 files in v4 format.
- Risks: (1) Strict v2 clone risk against ncbi_geo_mm285_methylation_idat_mean_u16. Both are lognormal-ish integer scanner intensities, and neighbouring CEL cells along a row belong to different probe sets, so local correlation is weak. What may separate them is the 1164-stride PM/MM pairing and the chip spatial layout; I estimate roughly even odds. (2) The builder must filter by format via the 600-byte header range probe or a post-download magic check. (3) Data come from human cancer cell lines, not individuals; they are public GEO data under the accepted NCBI public-data basis.
- Probe evidence: filelist.txt: 917 CEL.gz files, 4.64 GB in total, 4.4-5.8 MB each; RAW.tar 4.3G. Range GET of the first 200 KB of GSE36133_RAW.tar and of the first 150 KB of GSM887434.CEL.gz, both decompressed: magic 64 / v4, Cols=1164 Rows=1164, algorithm 'Percentile', params 'Percentile:75;CellMargin:2;...AlgVersion:6.0'. In 37,658 to 50,000 decoded cells: 0 non-integer means, range 38-34,623, npixels=25 throughout, first-row checkerboard 113/10915/129/11772. One-byte range GET with -L on a GSM CEL.gz returns 206. 600-byte header probes on 17 GSMs: 14 v4 and 3 Calvin. README.ftp sentence verified.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_16bit/scout.20261221_061204_522235.jsonl`).
