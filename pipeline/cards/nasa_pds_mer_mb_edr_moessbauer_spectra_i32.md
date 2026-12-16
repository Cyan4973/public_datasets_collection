# Mars Exploration Rovers Opportunity and Spirit MIMOS II Moessbauer Spectrometer Raw EDRs (PDS mer1/mer2-m-mb-2-edr-ops-v1): 512-Channel Backscatter Moessbauer Count Spectra per Temperature Window and Detector, Native 24-bit LSB Integers as Int32

- Candidate id: `nasa_pds_mer_mb_edr_moessbauer_spectra_i32`
- Width: int32
- Quantity: MIMOS II 57Fe backscatter Moessbauer spectra: raw counts per Doppler-velocity channel (511 counting channels after the lifetime word) for each of 5 detectors (4 backscatter + reference) and up to 13 temperature windows per EDR readout; high baseline (~8e3-2e5) with Poisson noise and shallow absorption dips
- Source: https://pds-geosciences.wustl.edu/mer/
- Resources: https://pds-geosciences.wustl.edu/mer/mer1-m-mb-2-edr-ops-v1/mer1mb_0xxx/data/, https://pds-geosciences.wustl.edu/mer/mer2-m-mb-2-edr-ops-v1/mer2mb_0xxx/data/, https://pds-geosciences.wustl.edu/mer/mer1-m-mb-2-edr-ops-v1/mer1mb_0xxx/index/index.tab, https://pds-geosciences.wustl.edu/mer/mer2-m-mb-2-edr-ops-v1/mer2mb_0xxx/index/index.tab, https://pds-geosciences.wustl.edu/mer/mer1-m-mb-2-edr-ops-v1/mer1mb_0xxx/data/sol0011/1b129159452edr0224n1921n0m1.lbl
- License: CC0-1.0 (NASA science data license for NASA-led mission data)
- License evidence: https://science.data.nasa.gov/about/license
- License quote: Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data.
- Natural record: One MB EDR readout product (.dat, 163,840 bytes, 5 x 32768-byte records): MOESSBAUER_SPECTRA_1 (6 temp windows x 5 det x 512, start byte 11777) and MOESSBAUER_SPECTRA_2 (7 x 5 x 512, start byte 69633); primary = all non-empty window/detector spectra of the readout, channels 1..511
- Estimated samples: 2,000
- Estimated primary values: 40,000,000
- Estimated download bytes: 370,000,000
- Estimated primary bytes: 160,000,000
- Decode path: curl .dat (+ .lbl) listed in index/index.tab (1,079 MER-1 + 932 MER-2 rows); Python: read 3-byte little-endian signed integers (int.from_bytes(b[i:i+3],'little',signed=True)) at the label-declared START_BYTE offsets for MOESSBAUER_SPECTRA_1/_2; drop all-zero window spectra; split channel 0 (spectrum lifetime) to an auxiliary series; write int32 LE via array('i'). Parse offsets from each PDS3 label rather than hardcoding.
- Novelty kind: new_modality
- Measurement type: mossbauer_spectrum
- Instrument line: MER MIMOS II backscatter 57Fe Moessbauer spectrometer (Univ. Mainz), Opportunity and Spirit
- Archive collection: nasa_pds_geosciences
- Novelty evidence: novelty.py --url mer1-m-mb-2-edr-ops-v1: same host only (22 other PDS Geosciences recipes, none MER MB); --type mossbauer_spectrum: 0 same-type families at any width; no 'moessbauer/mossbauer/_mb_' hits in datasets/, attempts/dataset_status.tsv, pipeline/candidates.tsv or downstream. Moessbauer spectroscopy absent from novelty.py --vocabulary.
- Homogeneity: One instrument design (MIMOS II, two flight units), one quantity (counts per velocity channel), one unit, one EDR product type. Reference detector (det 5) shares the same unit; could be kept or emitted as a separate series if its regime differs. Channel-0 lifetime words are auxiliary. 24-bit native values in an int32 container (no 24-bit width exists; 3rd byte genuinely used, values up to ~3.8e5 seen).
- Risks: Successive readouts of a multi-sol integration are cumulative, so consecutive EDRs are similar-shaped (not identical bytes); builder may consider keeping all readouts as distinct natural products or deduping by lifetime reset. Some windows empty (4 of 13 in the probe). Strict v2 distinctness unverified: high-baseline Poisson counts could approach other i32/u32 count families. MB hardware provided by Univ. Mainz but mission NASA/JPL-led and labels carry no restrictive notice.
- Probe evidence: Directory listings live for both rover volumes; one-byte range GET on mer2 index.tab returned 206. index.tab: 1,079 MER-1 products over 553 sols (2-2893); MER-2 inventory 932 rows. Label: RECORD_BYTES 32768, FILE_RECORDS 5, COUNTS DATA_TYPE LSB_INTEGER BYTES 3, 'The first channel of each spectrum contains the lifetime'. Range GET (125 KB) of sol0011 EDR: S1 windows 0-3 and S2 windows 2-6 populated; per-spectrum channel ranges e.g. 17947-20316, 69035-72032, 187730-193482; lifetimes 105318-378237; windows S1 4-5 and S2 0-1 all zero.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_32bit/scout.20261215_225840_360985.jsonl`).
