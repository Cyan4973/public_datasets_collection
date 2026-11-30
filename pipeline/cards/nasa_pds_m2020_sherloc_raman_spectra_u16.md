# Mars 2020 SHERLOC Deep-UV (248.6 nm) Resonance Raman and Fluorescence Spectrometer Raw Active-Region CCD Spectra on Mars (ERA Products, 3 Regions x 2148 Channels per Laser Point), Native 16-bit Counts as UInt16

- Candidate id: `nasa_pds_m2020_sherloc_raman_spectra_u16`
- Width: uint16
- Quantity: Raw CCD counts (16-bit ADC, observed 0..61036) of deep-UV laser-induced Raman and fluorescence spectra. They are read out in three active CCD spectral regions of 2148 channels each, one spectrum per scanned laser point (100 shots/spectrum typical).
- Source: https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_sherloc/data_raw/
- Resources: https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_sherloc/data_raw/collection_data_raw_inventory.csv, https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_sherloc/data_raw/sol_00161/, https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_sherloc/data_raw/sol_00161/SS__0161_0681251485_550ERA__0060000SRLC16000_1_____J06.CSV, https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_sherloc/data_raw/sol_00161/SS__0161_0681248280_375ERA__0060000SRLC10203_108___J06.xml, https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_sherloc/readme.txt
- License: NASA PDS public archive (NASA SMD open science-information policy); SHERLOC is a NASA JPL instrument
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: It is Science Mission Directorate (SMD) policy, consistent with NASA and Federal policies, that information produced from SMD-funded scientific research activities be made publicly available.
- Natural record: One SHERLOC ERA raw observational product (one spectral scan of a target). Its ACTIVE_SPECTRA_REGION_1/2/3 tables each hold N records (laser points, 100 in the sol-161 examples) x 2148 ASCII_Integer channels. Sample = one ERA product's region spectra (points x 2148), with regions as three series or one series per product in region order (builder's choice). ERB twin products and the ESP/EPA/EXH engineering products are excluded.
- Estimated samples: 180
- Estimated primary values: 80,000,000
- Estimated download bytes: 450,000,000
- Estimated primary bytes: 160,000,000
- Decode path: The CSV is a multi-section text file. Section headers are lines such as 'ACTIVE_SPECTRA_REGION_1:', followed by a 'R1_Channel_0,...' header line and then one comma-separated integer line per laser point (2148 ints). Parse with str.split(','), validate 2148 ints within 0..65535, and pack as '<H'. The companion PDS4 .xml declares 'The spectrum consists of 2148 comma-separated ASCII integer values' and the record count, so download.sh/verify can cross-check it. Pure stdlib.
- Novelty kind: new_modality
- Measurement type: raman_fluorescence_spectrum
- Instrument line: m2020_sherloc_duv_spectrometer_ccd
- Archive collection: nasa_pds_geosciences_m2020_sherloc
- Novelty evidence: novelty.py --url on the data_raw path: no SHERLOC recipe. The geosciences host carries ChemCam LIBS u16, SuperCam mic i16 and the PIXL XRF candidate (different instruments and physics). Terms 'SHERLOC' and 'Raman' have no matches. 'fluorescence' matches only microscopy/FLIM/calcium families and PIXL X-ray fluorescence. --type raman_fluorescence_spectrum returns 0 members. Deep-UV Raman/fluorescence CCD spectra are not in local, staging, ledger or downstream at any width.
- Homogeneity: One instrument (SHERLOC spectrometer CCD), one product type (ERA active-region raw spectra), one unit (raw 16-bit counts, uncalibrated, no dark subtraction). Regions R1/R2/R3 have different count levels (R1 medians ~260-330 and max ~9.8k in one scan; R2 up to ~52k). Keep them as separate series, or document the fixed region order. ERB, which appears to be a twin readout of the same scans, is excluded to avoid duplication.
- Risks: ASCII CSV is ~2.5x larger than the u16 output. ERA sizes vary widely (143 KB to 33 MB), so the builder should pin a size-bounded subset of ERA products across many sols (696 ERA over 155 sols are available). Leading channels are 0 (masked CCD columns), a small fraction of each spectrum. ChemCam LIBS u16 spectra are the nearest existing family, but SHERLOC's broad fluorescence backgrounds and Raman bands at 100-point raster scale should differ. ERA vs ERB semantics should be confirmed from the SHERLOC SIS in data_raw labels/documents.
- Probe evidence: Fetched collection_data_raw_inventory.csv (15,720 lines): 696 ERA, 696 ERB and 1425 ERP products across 155 sols. Listed sol_00161 with sizes. Fetched the 143,750-byte ERA SS__0161_0681251485_550ERA (sections ACTIVE_SPECTRA_REGION_1..3 with 2148-int lines) and a 2.5 MB prefix of the 3.09 MB ERA SS__0161_0681248280_375ERA. Decoded 100 x 2148 spectra in R1/R2 and 43 in R3: values 0..61036, R2 per-spectrum max ~51k. The .xml label confirms ASCII_Integer, 2148 values, 100 records per region.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_084321_404694.jsonl`).
