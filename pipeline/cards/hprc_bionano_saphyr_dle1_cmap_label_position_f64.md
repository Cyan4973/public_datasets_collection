# HPRC Bionano Saphyr DLE-1 Optical Genome Maps: De Novo Consensus-Map Label Positions (CMAP 0.2 'Position', bp), Float64

- Candidate id: `hprc_bionano_saphyr_dle1_cmap_label_position_f64`
- Width: float64
- Quantity: Base-pair position of each DLE-1 (CTTAAG) fluorescent label along each de novo assembled Bionano consensus genome map. Monotonically increasing within a map, written to 0.1 bp, reaching ~1.1e8 bp (10 significant digits), so float32 cannot hold them exactly.
- Source: https://registry.opendata.aws/hpgp-data/
- Resources: https://human-pangenomics.s3.amazonaws.com/?list-type=2&prefix=working/HPRC/HG00438/raw_data/bionano/, https://human-pangenomics.s3.amazonaws.com/working/HPRC/HG00438/raw_data/bionano/HG00438_Saphyr_DLE1_3680628.cmap, https://human-pangenomics.s3.amazonaws.com/working/HPRC/HG02717/raw_data/bionano/HG02717_Saphyr_DLE1_3680578.cmap, https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/hpgp-data.yaml
- License: CC0-1.0
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/hpgp-data.yaml
- License quote: License: "[Creative Commons CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/deed.en)" (AWS Open Data registry entry for s3://human-pangenomics); the same evidence backs the accepted hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8 and hprc_revio_fiberseq_hifi_pulse_width_u8.
- Natural record: One sample's de novo consensus genome-map set (one <sample>_Saphyr_DLE1_<job>.cmap, ~417 maps, ~1.04M label rows). Primary = the 'Position' column of rows with LabelChannel==1, in file order. LabelChannel==0 rows are the map-end sentinel (value = ContigLength); drop them or document them. A per-CMapId sample is an alternative if its median is at least 1,000.
- Estimated samples: 30
- Estimated primary values: 31,000,000
- Estimated download bytes: 2,900,000,000
- Estimated primary bytes: 250,000,000
- Decode path: Tab-separated text: skip '#' lines, keep column 5 (LabelChannel)=='1', parse column 6 (Position) with float() into array('d'), write little-endian f64. Header: 'CMAP File Version: 0.2', '#f int float int int int float ...'. Pin size and ETag per file.
- Novelty kind: new_modality
- Measurement type: optical_genome_map_label_positions
- Instrument line: Bionano Genomics Saphyr (DLE-1), Solve/RefAligner de novo assembly
- Archive collection: aws_human_pangenomics_hprc
- Novelty evidence: novelty.py --url (HPRC cmap) --terms cmap saphyr 'genome map', and separately bionano bnx 'optical map' giab: no URL, recipe, registry or downstream matches; the only ledger hit is an unrelated 'cmap' substring in N-CMAPSS. The vocabulary has no optical-mapping type; genomic_positions holds reference annotation coordinates at 32 bit. The accepted HPRC recipes use ONT and Revio reads, not the bionano/ directory. --type optical_genome_map_label_positions returned 0.
- Homogeneity: Single instrument and chemistry: Bionano Saphyr, DLE-1 (CTTAAG; BNGFLGR001), Solve/RefAligner assembly, CMAP 0.2, one assembly per HPRC year-1 sample; all 30 files are 96-98 MB with the same naming pattern. Unit bp on a 0.1 lattice. Check the RefAligner version in each header and drop outliers. Do not mix in other columns (StdDev, Coverage, ...); at most they are auxiliary.
- Risks: (1) Derived consensus product, not raw molecules; the raw Saphyr BNX positions are integers. (2) Extraction ratio ~1/12 (2.9 GB for ~250 MB); cap to ~15 samples if the budget is tight. (3) Long monotone runs could be compression-equivalent to existing monotone f64 families; zlsim is untested. (4) Sentinel end rows need a documented policy.
- Probe evidence: An S3 listing over 399 HPRC sample prefixes found 30 samples with a Saphyr_DLE1 .cmap (96.6-98.4 MB): HG00438, HG00621, HG00673, HG00735, HG00741, HG01071, HG01106, HG01123, HG01175, HG01258, HG01358, HG01361, HG01891, HG01928, HG01952, HG01978, HG02148, HG02257, HG02486, HG02559, HG02572, HG02622, HG02630, HG02717, HG02886, HG03453, HG03471, HG03516, HG03540, HG03579. Range GET bytes=0-0 returned 206. Header: 'CMAP File Version: 0.2', 'Number of Consensus Maps: 417'. Sample rows: '31 109250786.6 20884 1 1 13508.8 ...' and '202 58267894.2 11294 4482 1 23828696.3 ...'. A 2 MB slice had 21,484 rows at 93.1 B/row, about 1.04M rows per file.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_115601_338127.jsonl`).
