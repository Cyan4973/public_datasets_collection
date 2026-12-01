# BioImage Archive S-BIAD3694: Raw Imaging Mass Cytometry (Standard BioTools Hyperion) of Human Kidney Biopsies, 35-Channel Per-Pixel Metal-Isotope Ion Counts (steinbock img stacks), Native Float32 TIFF

- Candidate id: `bia_sbiad3694_imc_kidney_ion_counts_f32`
- Width: float32
- Quantity: Per-pixel ion counts (1 µm laser-ablation spot) for 35 lanthanide/metal-isotope mass channels, i.e. antibody-tag abundance measured by time-of-flight mass cytometry. The counts are dual-count corrected, so most values are 0 or small integers, with fractional values where pulse-height correction applies.
- Source: https://www.ebi.ac.uk/biostudies/BioImages/studies/S-BIAD3694
- Resources: https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/694/S-BIAD3694/Files/bia_filelist_all.tsv, https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/694/S-BIAD3694/Files/Discovery/Batch1/img/Batch1_007.tiff, https://www.ebi.ac.uk/biostudies/api/v1/files/S-BIAD3694?start=0&length=500, https://www.ebi.ac.uk/biostudies/api/v1/studies/S-BIAD3694
- License: CC0-1.0
- License evidence: https://www.ebi.ac.uk/biostudies/api/v1/studies/S-BIAD3694
- License quote: Study attribute "License : CC0" on S-BIAD3694 ("Raw imaging mass cytometry data of human kidney biopsies with acute interstitial nephritis, acute tubular injury, and reference tissue").
- Natural record: One IMC region-of-interest acquisition: one steinbock 'img' multi-page TIFF holding 35 channel planes (C x H x W, e.g. 35 x 926 x 407), uncompressed little-endian float32 (BitsPerSample 32, SampleFormat 3, Compression 1, one strip per page). Segmentation masks in masks/ are auxiliary and should be skipped.
- Estimated samples: 22
- Estimated primary values: 225,000,000
- Estimated download bytes: 900,000,000
- Estimated primary bytes: 900,000,000
- Decode path: curl each selected Discovery-cohort img/*.tiff (sizes and paths come from bia_filelist_all.tsv or the BioStudies files API). In stdlib Python, parse the classic TIFF IFD chain (II*, tags 256/257/258/259/273/279/339), check uncompressed float32 with 35 pages and images=35 in the ImageJ description, then read each page strip with struct/array('f'). Write the 35xHxW stack as LE float32. Download size equals primary size; there is no container overhead.
- Novelty kind: new_modality
- Measurement type: imaging_mass_cytometry_ion_counts
- Instrument line: standard_biotools_hyperion_imc
- Archive collection: ebi_bioimage_archive
- Novelty evidence: novelty.py --url for the S-BIAD3694 FTP path matches only other BIA studies on the same host (FLIM u16, MINFLUX f64). --terms 'imaging mass cytometry' and steinbock give no recipe, registry, ledger or downstream hits (the only 'hyperion' hit is the unrelated infrasound sensor). --type imaging_mass_cytometry_ion_counts and --archive ebi_bioimage_archive have no members. Mass-cytometry imaging is absent from the vocabulary; the nearest are flow_cytometry_events (u32 FCS) and mass_spectrum_* (not imaging).
- Homogeneity: Restrict to the Discovery cohort (Yale; Batch1-23, 255 ROIs, ~45 GB), which uses one 35-channel panel, one Hyperion pipeline and one steinbock export. Headers checked on Batch1_007, Batch16_001 and Batch23_001 all report images=35, channels=35. Exclude the Validation cohort (Johns Hopkins), which may use a different panel or instrument. Select ~20-25 ROIs of 20-60 MB spread over many batches and roi_types (reference/comparator/AIN), not the few 400 MB-1.1 GB giants. All channels share one unit (ion counts per laser shot/pixel) and one generation process.
- Risks: (1) steinbock 'img' output may apply hot-pixel filtering (default threshold 50). It is still the published raw-count product, but this should be documented. (2) Human tissue: CC0, de-identified FFPE biopsies, only coded patient_id fields; image pixels carry no personal identifiers. (3) Values are very sparse (~85% zeros in a probe of channel 1). The judge must accept a zero-dominated sample as genuine for IMC, since that is the native state of the measurement, not fill. (4) Per-ROI samples are large (20-60 MB), which is fine under collect-not-prepare. (5) Released 2026-08, so pin file sizes and checksums.
- Probe evidence: BioStudies search found 18 IMC studies. S-BIAD3694 info is public: httpLink https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/694/S-BIAD3694, 1030 files (325 img TIFFs, the rest masks); the Discovery batches total ~45 GB, with medians of 27-250 MB per ROI. A range GET (bytes 0-65535, HTTP 206) of Discovery/Batch1/img/Batch1_007.tiff (52,769,900 B) gave: II*; IFD with 407x926, BitsPerSample 32, Compression 1, SampleFormat 3, StripByteCounts 1,507,528; ImageJ description 'images=35 channels=35'; software tifffile.py; 52,769,900/1,507,528 = 35 pages. Pixel probe of 16,292 values: 13,858 zeros, 14,707 integral values, maximum 42.99, most common values 0, 1, 2, 3, with fractional values such as 1.1191, 1.0258, 0.528. Header range GETs on Batch16_001 and Batch23_001 also showed 35 channels.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_180534_390386.jsonl`).
