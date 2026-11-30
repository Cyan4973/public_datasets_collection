# Mars 2020 PIXL Micro-XRF Raster Scans: Per-Position (PMC) 4096-Channel X-ray Fluorescence Photon-Count Histograms, Detector A (ENA products, PDS4 ASCII_Integer), Native Counts as UInt16

- Candidate id: `nasa_pds_m2020_pixl_xrf_histograms_u16`
- Width: uint16
- Quantity: Energy-dispersive X-ray fluorescence spectra: photon counts per 4096 energy channels recorded by PIXL's silicon drift detector A at each motion-counter (PMC) position of a micro-XRF raster over Martian rock/regolith targets (~10-15 s live time per position).
- Source: https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_pixl/data_raw_spectroscopy/
- Resources: https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_pixl/data_raw_spectroscopy/collection_data_raw_spectroscopy_inventory.csv, https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_pixl/data_raw_spectroscopy/sol_00125/PS__0125_0678032243_000ENA__00417120483005510093___J02.CSV, https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_pixl/data_raw_spectroscopy/sol_00125/PS__0125_0678032243_000ENA__00417120483005510093___J02.xml
- License: NASA PDS public data (NASA SMD open scientific data policy), same basis as accepted nasa_pds_msl_chemcam_libs_edr_spectra_u16 and nasa_pds_m2020_supercam_libs_mic_audio_i16
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: It is Science Mission Directorate (SMD) policy, consistent with NASA and Federal policies, that information produced from SMD-funded scientific research activities be made publicly available.
- Natural record: One PMC spectrum: the 4096-channel histogram row of an ENA product (one raster position, detector A). ENA products hold one row per PMC (sampled products: 121 rows in a 1.2 MB file, ~1,600 rows in a 15.7 MB file). Recommend one sample per PMC spectrum (4096 values, above the median floor); a per-product 2-D sample is the alternative.
- Estimated samples: 32,000
- Estimated primary values: 131,000,000
- Estimated download bytes: 315,000,000
- Estimated primary bytes: 262,000,000
- Decode path: curl the ENA .CSV (+ .xml label) for ~20 ENA products picked content-blind and evenly spaced over the 247 ENA entries in the collection inventory. Actual filenames carry version suffixes (e.g. ___J02.CSV), so resolve them from the sol_NNNNN/ directory listings, not the inventory names. Parse with Python csv: header row, then one row per PMC; columns channel_1..channel_4096 are the HISTOGRAM group (label: 4096 repetitions, ASCII_Integer). Emit them as little-endian uint16, and reject a product if any value is <0 or >65535. The metadata columns (SCLK, PMC, live_time, num_events...) are optional auxiliaries. Exclude EBA/EBB bulk sums (max 367,901, which overflows u16) and EMA/EMB/EPN/EDA/EDB/EPD.
- Novelty kind: new_modality
- Measurement type: xrf_spectrum
- Instrument line: Mars 2020 PIXL (Planetary Instrument for X-ray Lithochemistry) silicon drift detector A
- Archive collection: nasa_pds_geosciences_m2020_pixl
- Novelty evidence: novelty.py --url .../mars2020_pixl/ --terms pixl 'x-ray fluorescence' xrf: no recipe, registry, ledger, downstream or downstream_registry match (host shared only with other PDS Geosciences recipes). --type xrf_spectrum: 0 members. The vocabulary has no XRF family; the nearest types are libs_emission_spectrum (ChemCam, optical plasma emission) and spectrum_1d (f32 XRD/IR), which are different physics. Energy-dispersive photon-counting histograms (Poisson counts, sharp K/L lines on a bremsstrahlung/scatter continuum) are a new modality.
- Homogeneity: Single instrument (PIXL), single detector (A, ENA), single product type (per-PMC normal histograms), fixed 4096-channel energy lattice, same counting process. Targets and dwell vary (rock, abrasion patches, regolith), but the unit (counts/channel) and scale do not. Keep detector B (ENB) out, or make it a second identical series only if the builder justifies it.
- Risks: (1) About 50% zeros per spectrum (channels below threshold or above ~28 keV): these are physical zero counts, not fill, but the judge may flag single-value dominance. (2) Must verify max ≤65535 on every row: sampled maxima are 5,576-7,017, but longer dwells could be higher; reject rows/products that overflow. (3) CSV-to-binary extraction ratio is ~1.2:1, fine. (4) Product sizes vary from 1 to 30 MB; pick products content-blind. (5) Rights rest on the NASA PDS public archive (no explicit CC text), same as accepted PDS recipes.
- Probe evidence: Directory listing live (259 sol directories). collection_data_raw_spectroscopy_inventory.csv lists ena 247, enb 246, ema/emb/eba/ebb 274 each, epn 178. Downloaded one 1.2 MB ENA CSV (sol 125): 121 rows x 4111 cols, channel_1..4096; per-row totals 47k-227k counts; max 7,017; 15,933 values >255; zero fraction 0.498. HEAD on 14 random ENA files: 0.98-30.1 MB, mean 15.7 MB. Label confirms the HISTOGRAM group of 4096 ASCII_Integer. EBA bulk max 367,901 (excluded).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_075617_283860.jsonl`).
