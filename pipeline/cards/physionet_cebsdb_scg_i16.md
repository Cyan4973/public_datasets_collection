# PhysioNet CEBS (Combined Measurement of ECG, Breathing and Seismocardiograms): Chest-Wall Seismocardiogram (SCG) Accelerometer Channel at 5 kHz, Basal and Post-Music 5-min Sessions, Native WFDB Int16 Codes

- Candidate id: `physionet_cebsdb_scg_i16`
- Width: int16
- Quantity: Seismocardiogram: chest-wall acceleration caused by cardiac mechanical activity, from a sternal accelerometer at 5 kHz
- Source: https://physionet.org/content/cebsdb/1.0.0/
- Resources: https://physionet.org/files/cebsdb/1.0.0/RECORDS, https://physionet.org/files/cebsdb/1.0.0/b001.hea, https://physionet.org/files/cebsdb/1.0.0/b001.dat, https://physionet.org/files/cebsdb/1.0.0/SHA256SUMS.txt
- License: ODC-By-1.0
- License evidence: https://physionet.org/content/cebsdb/1.0.0/
- License quote: License (for files): Open Data Commons Attribution License v1.0
- Natural record: The SCG channel (signal 4 of 4) of one CEBS b or p session record: 1-D int16 series of ~1.5 M samples (300 s at 5 kHz).
- Estimated samples: 40
- Estimated primary values: 59,900,000
- Estimated download bytes: 479,000,000
- Estimated primary bytes: 119,700,000
- Decode path: Parse the WFDB .hea (4 signals I, II, RESP, SCG at 5000 Hz, format 16), read the interleaved int16 with array('h'), and take the SCG column by its header index. Pure stdlib.
- Novelty kind: new_modality
- Measurement type: seismocardiography
- Instrument line: chest_accelerometer_scg_5khz
- Archive collection: physionet.org
- Novelty evidence: novelty.py --url https://physionet.org/content/cebsdb/1.0.0/ --terms seismocardiogram cebs: no match in any layer. --type seismocardiography: 0 members. The nearest existing types are inertial_vibration accelerometers and PCG audio.
- Homogeneity: Use only the 20 b and 20 p records (same device chain, 5 kHz, ~300 s each). The 20 long m records (~50 min) are the same regime but are left out to bound the download. One quantity, with per-record gains (32.8 to over 900 codes per mV) and a probe lattice step of ~75 codes.
- Risks: (1) Width honesty: the ~75-code lattice means effective resolution is about 9–10 bits; disclose the per-sample gcd or step. (2) Oversampled, with 49% zero deltas. (3) Device details come from the source paper and were not re-verified. (4) Only 25% of the downloaded bytes are kept (3 other channels are interleaved).
- Probe evidence: Content page: ODC-By 1.0, 2.7 GB. All 60 headers were fetched, all '4 5000'; b and p average ~300 s and m averages 2,985 s. SCG in b+p totals ~120 MB from ~479 MB of .dat. A 40 KB range GET of b001.dat decoded SCG as 6989, 7064, 7064, 7140, ... with a delta histogram of {0: 2441, ±75: ~1790}.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_160837_102470.jsonl`).
