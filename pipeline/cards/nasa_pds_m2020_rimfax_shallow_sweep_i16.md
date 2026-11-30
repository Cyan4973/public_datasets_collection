# Mars 2020 RIMFAX (Radar Imager for Mars' Subsurface Experiment) Raw EDR Stepped-Frequency Ground-Penetrating-Radar Soundings, Shallow Config 26 (12.5 MHz gate, 150-1200 MHz, 305 Frequency Steps), Native Big-Endian Int16 DN

- Candidate id: `nasa_pds_m2020_rimfax_shallow_sweep_i16`
- Width: int16
- Quantity: Uncalibrated RIMFAX receiver digital number per frequency increment (raw frequency-domain stepped-frequency GPR sounding, before IFFT): 305 samples per sounding, 118 soundings per EDR product.
- Source: https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_rimfax/
- Resources: https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_rimfax/data_raw/, https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_rimfax/data_raw/collection_data_raw_inventory.csv, https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_rimfax/data_raw/sol_00335/XM1_0335_0696685580EDR0090178N10A_1AD1rfax00201J05.DAT
- License: LicenseRef-NASA-PDS (NASA SMD open data policy; public PDS archive)
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: It is Science Mission Directorate (SMD) policy, consistent with NASA and Federal policies, that information produced from SMD-funded scientific research activities be made publicly available.
- Natural record: One RIMFAX EDR product (.DAT plus .xml label): a PDS4 Table_Binary of 118 soundings x 305 SignedMSB2 values (71,980 bytes, 35,990 values) recorded in one configuration. Keep only products whose label gives mars2020:config_id 26 / gate_frequency 12.5 MHz (305 repetitions).
- Estimated samples: 980
- Estimated primary values: 35,270,000
- Estimated download bytes: 86,000,000
- Estimated primary bytes: 70,540,000
- Decode path: Enumerate products from the per-sol HTTP listings (data_raw/sol_NNNNN/) or from collection_data_raw_inventory.csv (16,692 EDR products, 602 sols). For each EDR, read the ~15 KB .xml label (<records>, <repetitions>, mars2020:config_id, gate_frequency) and keep config 26 with 305 repetitions. Read the .DAT as big-endian int16 (array('h').byteswap()): rows are soundings in record order, columns are frequency increments from low to high. Store little-endian int16. Verified on 3 real config-26 products from sol 335: values -27069..24371, ~11.8k distinct values per product, no fill.
- Novelty kind: new_modality
- Measurement type: stepped_frequency_gpr_sweep
- Instrument line: Mars 2020 RIMFAX gated FMCW / stepped-frequency ground-penetrating radar (150-1200 MHz)
- Archive collection: pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_rimfax
- Novelty evidence: novelty.py --url (RIMFAX bundle): same host only (15 PDS Geosciences recipes, none RIMFAX). --terms RIMFAX 'ground penetrating' stepped-frequency: no matches. --type stepped_frequency_gpr_sweep: 0. Existing radargram families are time-domain; this is raw frequency-domain data from a Mars rover. Local zlsim pre-check (config 26, 3 products): nearest feature distance 0.0529 (hyg_star_absolute_mag), then 0.0595 (musopen piano). Own greedy compressor 1.6432 vs best library compressor venere_nir_hsi 1.6186 (1.5% loss, but not a feature neighbour); hyg is not in the top 5 for compression, so no family is close on both axes. Deep config 214 is redundant (esc50 compressor equals own, distance 0.038) and config 78 is near-incompressible (1.18); both are excluded.
- Homogeneity: A single configuration only: config_id 26 (150-1200 MHz sweep, 12.5 MHz gate, 305 steps, SURFACE_NOMINAL). Configs 78 (3.1 MHz gate, 610 steps) and 214 (735 kHz gate, 2441 steps) are different regimes and must be excluded. Same instrument, units and record shape throughout.
- Risks: The breadth margin is thin: feature distance 0.0529 vs the 0.05 threshold, measured on 3 products from one sol. The nearest neighbour is the HYG star-magnitude family, which also matched the rejected Juno RSR and Parkes recipes. The ~982-product count for config 26 is an unverified estimate (it assumes a filename code maps to config 26); the builder must filter on each label's config_id, reading up to ~16k labels (~250 MB) or sampling sols. RIMFAX was built by FFI (Norway) but is a NASA Mars 2020 payload in NASA PDS, the same footing as the accepted SuperCam recipe; the bundle carries no explicit CC text.
- Probe evidence: Listed the bundle (data_raw, data_calibrated, data_hk, browse_radargram, document) and data_raw/ (602 sols); fetched collection_data_raw_inventory.csv (3.3 MB). The sol-335 label for the 1AD1 product gives records 118, repetitions 305, SignedMSB2, config_id 26, gate 12.5 MHz, 150-1200 MHz. Read the labels for config 78 (610 repetitions) and config 214 (2441 repetitions). Downloaded 5 DAT products (~0.8 MB total).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_114926_684079.jsonl`).
