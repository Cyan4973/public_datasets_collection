# PhysioNet PmatData Experiment I: Vista Medical FSA SoftFlex 2048 In-Bed Pressure-Mat Frame Sequences (32x64 Sensors, 1 Hz), Native Integer Counts as UInt16

- Candidate id: `physionet_pmd_vista_fsa_pressure_map_u16`
- Width: uint16
- Quantity: Raw interface-pressure readings from a 32x64 force-sensing-array bed mat (Vista Medical FSA SoftFlex 2048) under a person lying in a given posture. 2048 sensor counts per frame, 1 frame/s, documented range 0-1000 with rare saturation values up to 3841.
- Source: https://physionet.org/content/pmd/1.0.0/
- Resources: https://physionet.org/files/pmd/1.0.0/experiment-i/, https://physionet.org/files/pmd/1.0.0/experiment-i/S1/1.txt, https://physionet.org/files/pmd/1.0.0/SHA256SUMS.txt
- License: ODC-By-1.0
- License evidence: https://physionet.org/content/pmd/1.0.0/
- License quote: 'Anyone can access the files, as long as they conform to the terms of the specified license. License Open Data Commons Attribution License v1.0'
- Natural record: One posture recording file (subject Sx, posture n.txt): about 80-120 frames x 2048 sensors, stored as one uint16 series in row-major frame order (frame, row, col). Example: S1/1.txt = 82 frames = 167,936 values.
- Estimated samples: 221
- Estimated primary values: 45,000,000
- Estimated download bytes: 104,000,000
- Estimated primary bytes: 90,000,000
- Decode path: Pure stdlib: each text line is one frame of 2048 tab-separated integers; int() each token and check len == 2048 per line. Pack as '<H'. Use Experiment I only: 13 subjects x 17 postures = 221 files, 103,920,840 bytes by directory listings. Experiment II uses a different mat (27x64, averaged frames, air/sponge mattresses) and is excluded for homogeneity.
- Novelty kind: new_modality
- Measurement type: pressure_sensor_array_map
- Instrument line: Vista Medical FSA SoftFlex 2048 bed pressure mat
- Archive collection: PhysioNet PmatData (pmd 1.0.0)
- Novelty evidence: No tactile, pressure-mat or force-sensing-array type exists in the vocabulary. force_plate_signal (single-platform force/moment) and laser/depth types are different. novelty.py --url pmd and --terms pmd/bed: same host only, no term matches in any layer.
- Homogeneity: A single mat model and acquisition (Experiment I, FSA SoftFlex 2048, 1 Hz raw frames). Posture and subject vary inside one regime, so a single family.
- Risks: Value distribution: S1/1.txt has 33% zeros (unloaded sensors), 97% of values <=255, 0.5% >1000 (saturation near 3840). The judge may call it zero-heavy or near-8-bit, but values clearly exceed 255, so uint16 is the native minimum. A small corpus (13 subjects). Frames within a file are highly correlated (static posture), which is natural.
- Probe evidence: Listings for S1..S13 total 221 .txt files, 103,920,840 B. Downloaded S1/1.txt (434 KB): 82 lines x 2048 integers, min 0, max 3841, 32.8% zeros, no decimals.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_002826_537541.jsonl`).
