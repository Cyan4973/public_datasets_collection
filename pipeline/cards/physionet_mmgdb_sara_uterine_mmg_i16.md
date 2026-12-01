# PhysioNet MMG Database: Uterine Magnetomyography from the 151-Channel SARA SQUID Array (UAMS, Women in Labor Triage, 147–148 Channels at 32 Hz, 0.1–1 Hz Band), Native WFDB Int16 Codes

- Candidate id: `physionet_mmgdb_sara_uterine_mmg_i16`
- Width: int16
- Quantity: Uterine smooth-muscle magnetic field (pT) measured by SQUID gradiometers over the pregnant abdomen, band-limited to 0.1–1 Hz
- Source: https://physionet.org/content/mmgdb/1.0.0/
- Resources: https://physionet.org/files/mmgdb/1.0.0/RECORDS, https://physionet.org/files/mmgdb/1.0.0/202_38w0d.hea, https://physionet.org/files/mmgdb/1.0.0/202_38w0d.dat, https://physionet.org/files/mmgdb/1.0.0/SHA256SUMS.txt
- License: ODC-By-1.0
- License evidence: https://physionet.org/content/mmgdb/1.0.0/
- License quote: License (for files): Open Data Commons Attribution License v1.0
- Natural record: One complete recording: int16 array [147–148 channels x 20,160–35,520 samples] at 32 Hz (10–18.5 min). The 'sensorpositions' geometry record is excluded.
- Estimated samples: 25
- Estimated primary values: 112,000,000
- Estimated download bytes: 226,000,000
- Estimated primary bytes: 225,000,000
- Decode path: Parse the WFDB .hea (nsig 147/148, fs 32, format 16) and read the .dat as interleaved little-endian int16 via array('h'). Reshape to channel-major in pure stdlib and emit the stored codes.
- Novelty kind: new_modality
- Measurement type: uterine_magnetomyography
- Instrument line: sara_151ch_squid_gradiometer_array
- Archive collection: physionet.org
- Novelty evidence: novelty.py --url https://physionet.org/content/mmgdb/1.0.0/ --terms magnetomyography uterine SARA: no match except the term 'uterine' in physionet_tpehg_ehg_i16 (an electrical EHG, a different physics). --type meg shows only brain MEG (Vectorview i16, CTF i32).
- Homogeneity: All 25 recordings come from the same SARA system with identical preprocessing (250 Hz downsampled to 32 Hz, 0.1–1 Hz bandpass, 0.25–0.35 Hz notch, mat2wfdb). One quantity (pT), with per-channel gains of ~15,000–20,000 codes per pT.
- Risks: (1) Only 25 records; this is the whole population. (2) Heavily preprocessed (filtered and requantized floats), so not instrument-native; disclose this. (3) Very smooth low-frequency signals may compress like existing smooth families; zlsim outcome unknown.
- Probe evidence: Content page: ODC-By 1.0, 215.7 MB. RECORDS has 26 entries (25 recordings plus sensorpositions). All headers were fetched: 24 records with 148 signals at 32 Hz and 1 with 147, total 225.8 MB of int16. A 59 KB range GET of 202_38w0d.dat decoded smooth channels, e.g. 4818, 4879, 4935, ... 5284 and -1690 ... -23194.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_160837_102470.jsonl`).
