# PhysioNet 'RR interval time series from healthy subjects' v1.0.0 (CC BY 4.0): 24-h Holter Beat-to-Beat RR Intervals of 147 Healthy Volunteers (1 month to 55 years), Integer Milliseconds on the ~7.8 ms Holter Sampling Lattice, UInt16

- Candidate id: `physionet_rr_healthy_holter_intervals_u16`
- Width: uint16
- Quantity: Beat-to-beat cardiac RR interval (time between successive R peaks) from long-term Holter ECG, in integer milliseconds. Artifact segments are removed and the series concatenated, as documented by the source.
- Source: https://physionet.org/content/rr-interval-healthy-subjects/1.0.0/
- Resources: https://physionet.org/files/rr-interval-healthy-subjects/1.0.0/, https://physionet.org/files/rr-interval-healthy-subjects/1.0.0/SHA256SUMS.txt, https://physionet.org/files/rr-interval-healthy-subjects/1.0.0/patient-info.csv, https://physionet.org/files/rr-interval-healthy-subjects/1.0.0/000.txt
- License: CC-BY-4.0
- License evidence: https://physionet.org/content/rr-interval-healthy-subjects/1.0.0/
- License quote: License (for files): Creative Commons Attribution 4.0 International Public License (open access; anyone can access the files)
- Natural record: One subject's complete long-term (about 24 h) RR interval series: one <ID>.txt file with one integer ms value per line, about 37k to 225k beats per file.
- Estimated samples: 147
- Estimated primary values: 23,000,000
- Estimated download bytes: 92,185,383
- Estimated primary bytes: 46,000,000
- Decode path: Use curl for each of the 147 <ID>.txt files listed in SHA256SUMS.txt (or the project ZIP, 16.9 MB) and verify SHA256. In Python, split each file on whitespace, int() each token, assert 1 <= v <= 65535, and pack as little-endian uint16 with struct.pack('<%dH'). Emit one sample per file in file order. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: heartbeat_rr_interval
- Instrument line: 24-h ambulatory Holter ECG recorders, R-peak detection with artifact removal (Irurzun et al. HRV database)
- Archive collection: physionet.org
- Novelty evidence: novelty.py --type heartbeat_rr_interval: 0 families at any width. --url and --terms ('RR interval', variability): no recipe, registry, ledger or downstream match for RR or HRV interval series. The nearest families are physionet_ctu_uhb_ctg_fhr_u16 (fetal heart RATE resampled at 4 Hz, bpm x100 multiples of 25, 0-dropout runs) and wearable_heart_rate u8 (Fitbit bpm). Neither is a per-beat interval series. NHANES actigraphy candidates were screened out for NCHS DUA terms, which do not apply here (CC BY 4.0 from the original authors).
- Homogeneity: One quantity, unit and generation process: Holter-derived RR in ms, integer, and every file is the same format. The age range (71 infants under 1 year, RR ~250-600 ms; adults ~600-1800 ms) changes the level, not the process or lattice, so all go in one series. No interleaving and no auxiliary series are needed. patient-info.csv (age, sex) is metadata only.
- Risks: (1) Strict v2: slowly varying positive integers could land near ctg_fhr_u16 or itrdb_ring_width_um_u16. However, the RR series has a distinctive alternating 7/8 ms rounding lattice (128 Hz Holter), 60-150 distinct values per file, and beat-to-beat roughness (delta entropy 4.1-5.6 bits). (2) Primary volume is moderate (~46 MB), but that is the entire published population. (3) The source states RR series are concatenated across removed artifacts (<=8%, <=20 s), a documented property of the files rather than a recipe invention. (4) Values are de-identified health data on open access under CC BY 4.0, like other accepted PhysioNet recipes.
- Probe evidence: Landing page: CC BY 4.0, 147 individuals, 'text files ... contain RR intervals in milliseconds', total uncompressed 87.9 MB, ZIP 16.9 MB. The directory listing has 147 numeric .txt files totalling 92,185,383 bytes (min 149,943, median 675,181, max 907,158; 110 '4xxx' files = 75.3 MB). HEAD on 000.txt returned Content-Length 437,840; 4005.txt 776,460; 4100.txt 653,819. 40 KB range probes: 4005.txt has 10,000 values, range 258-586, 60 distinct, zero-delta 15%, delta entropy 4.11 bits, zlib 3.21x, values 383/390/391/398/407 (the ~7.8 ms lattice). 005.txt has range 250-1828, 144 distinct, delta entropy 5.57 bits, zlib 2.13x, top values 750/789/797/625/586/578. All values exceed 255, so the upper byte is genuinely used.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_015120_016338.jsonl`).
