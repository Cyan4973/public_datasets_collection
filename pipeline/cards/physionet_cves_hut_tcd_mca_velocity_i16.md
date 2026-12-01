# PhysioNet CVES (Cerebral Vasoregulation in Elderly with Stroke) Head-Up-Tilt: Transcranial Doppler Middle-Cerebral-Artery Blood-Flow-Velocity Envelopes (MCA right/left, LabVIEW 500 Hz), Native WFDB Int16 Codes

- Candidate id: `physionet_cves_hut_tcd_mca_velocity_i16`
- Width: int16
- Quantity: Cerebral blood-flow velocity (cm/s) in the left and right middle cerebral arteries, measured by 2 MHz transcranial Doppler ultrasound (spectral max-velocity envelope) during head-up tilt testing
- Source: https://physionet.org/content/cves/1.0.0/
- Resources: https://physionet.org/files/cves/1.0.0/data/head-up-tilt/, https://physionet.org/files/cves/1.0.0/RECORDS, https://physionet.org/files/cves/1.0.0/SHA256SUMS.txt, https://physionet.org/files/cves/1.0.0/data/head-up-tilt/s0064-head-up-tilt.hea
- License: ODC-By-1.0
- License evidence: https://physionet.org/content/cves/1.0.0/
- License quote: License (for files): Open Data Commons Attribution License v1.0
- Natural record: One mcar or mcal channel (MCA velocity, right or left) of one subject's head-up-tilt WFDB record, i.e. a 1-D int16 series of 0.34–1.65 M samples (11–55 min at 500 Hz). Alternative: the [2, N] mcar+mcal pair per record.
- Estimated samples: 120
- Estimated primary values: 77,000,000
- Estimated download bytes: 780,000,000
- Estimated primary bytes: 155,000,000
- Decode path: curl the .hea/.dat pairs and parse the WFDB header (10 signals, 500 Hz, all format 16). The .dat is frame-interleaved little-endian int16 x10. In pure stdlib: array('h') or struct, then take the mcar and mcal columns by the indices given in the header signal names. Emit the stored int16 codes unchanged.
- Novelty kind: new_modality
- Measurement type: transcranial_doppler_blood_velocity
- Instrument line: transcranial_doppler_ultrasound_labview_500hz
- Archive collection: physionet.org
- Novelty evidence: novelty.py --url https://physionet.org/content/cves/1.0.0/ --terms transcranial doppler cerebral vasoregulation: no recipe, registry, ledger or downstream match for cves/vasoregulation. The only 'doppler' or 'transcranial' hits are radar velocity, HF Doppler, ADV, CTG FHR and the ULM mouse IQ. No transcranial Doppler or cerebral blood-velocity measurement type is in the vocabulary.
- Homogeneity: All 68 head-up-tilt records have identical layout (10 signals, 500 Hz, format 16, same LabVIEW tilt protocol). Use only the head-up-tilt group, not the sit-stand or 50 Hz transcranial-doppler groups. One quantity (MCA BFV, cm/s); radi, ABP, CO2 and the other channels are excluded. The WFDB conversion rescaled each channel to near-full int16 range, so gains differ per channel (median ~24,000 codes per cm/s). The probe shows a sample-and-hold envelope with an ~5-code lattice (13% zero deltas, ~480 distinct values per 2,000 samples).
- Risks: (1) 13 of 136 MCA channels have gains above 1e6 codes per cm/s (s0225, s0322, s0334, s0352, s0358, s0397, s0277), meaning near-constant input. Drop them with a pinned rule and disclose it. Twenty-eight more channels have gains of 60k–1e6 and need a content check. (2) The per-channel affine rescaling means the codes are not raw ADC counts and the lattice step varies per channel; disclose a per-sample step or gcd. (3) Byte-similarity risk: VitalDB AWP (a stepwise ADC waveform) was zlsim-matched to FLIR thermal. The TCD envelope is distinctive but unproven. (4) The full group is 1.55 GB of interleaved channels with no projection, so take a pinned subset of about 34 records (~780 MB). SHA256SUMS lists every .dat for pinning.
- Probe evidence: Content page: ODC-By 1.0. The RECORDS file lists 68 unique head-up-tilt records, and all 68 headers were fetched: every one is '10 500 N' with signals marker, ecg, abp, mcar, mcal, radi, thermst, flow_rate, o2, co2. The header sum gives 1,551.75 MB of .dat. A HEAD on a TCD .dat returns 302 to S3, then 200 with Content-Length 1,908,704. A 40 KB range GET of s0064-head-up-tilt.dat decoded mcar as -18848, -18838, -18843, ... with a step to -18170, and a 13% zero-delta fraction.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_160837_102470.jsonl`).
