# CTU-UHB Intrapartum Cardiotocography Database: Fetal Heart Rate (Doppler CTG) Traces at 4 Hz, Native WFDB Codes (0.01 bpm) as UInt16

- Candidate id: `physionet_ctu_uhb_ctg_fhr_u16`
- Width: uint16
- Quantity: Intrapartum fetal heart rate from Doppler-ultrasound cardiotocographs (STAN and Avalon fetal monitors). Stored in WFDB format 16 with gain 100/bpm, so each code is bpm*100 on a 0.25 bpm lattice (multiples of 25); 0 marks signal loss. Sampled at 4 Hz for up to 90 min before delivery.
- Source: https://physionet.org/content/ctu-uhb-ctgdb/1.0.0/
- Resources: https://physionet.org/files/ctu-uhb-ctgdb/1.0.0/, https://physionet.org/files/ctu-uhb-ctgdb/1.0.0/1001.hea, https://physionet.org/files/ctu-uhb-ctgdb/1.0.0/1001.dat
- License: ODC-By-1.0
- License evidence: https://physionet.org/content/ctu-uhb-ctgdb/1.0.0/
- License quote: 'Anyone can access the files, as long as they conform to the terms of the specified license. License Open Data Commons Attribution License v1.0'
- Natural record: One labour recording (record NNNN): the FHR channel, de-interleaved from the 2-signal format-16 .dat file, about 14k-19k values per record.
- Estimated samples: 552
- Estimated primary values: 9,800,000
- Estimated download bytes: 39,500,000
- Estimated primary bytes: 19,600,000
- Decode path: Pure stdlib: parse the .hea (line 2 = 'NNNN.dat 16 100(0)/bpm ... FHR', line 3 = UC). Unpack the .dat as '<h' interleaved [FHR, UC] and take the even indices. All FHR values are >=0 and <=~20000, so store as '<H' (or keep i16; both are native). UC (tocodynamometer, different quantity) is excluded or kept auxiliary.
- Novelty kind: new_quantity
- Measurement type: fetal_heart_rate_ctg
- Instrument line: Intrapartum Doppler cardiotocograph (STAN S21/S31, Philips Avalon FM40/FM50)
- Archive collection: PhysioNet CTU-UHB Intrapartum CTG Database 1.0.0
- Novelty evidence: There is no fetal-monitoring or cardiotocography family. wearable_heart_rate has only a Fitbit u8 per-second HR (adult, 8-bit); this is a 4 Hz fetal Doppler HR on a 0.01 bpm code lattice at 16 bits. The only 'fetal' hit is zenodo_hc18_fetal_head_ultrasound_u8 (B-mode images, unrelated). novelty.py --url ctu-uhb-ctgdb: same host only, no term match.
- Homogeneity: One channel (FHR), one unit and lattice (gain 100, 0.25 bpm steps), one database protocol (Czech Technical University and University Hospital Brno, 2010-2012). Stage-I (1xxx) and stage-II-containing (2xxx) records are the same quantity.
- Risks: Signal-loss zeros: 22% in 1001, 47% in 2001, so the zero-domination flag is likely and must be justified as the native dropout encoding. Low distinct-value count (~400 per record) and a stepwise trace. A modest total size (~20 MB primary), but it is the whole natural population.
- Probe evidence: Listing: 552 .dat files totalling 39,300,708 B. 1001.hea: '1001 2 4 19200 / 1001.dat 16 100(0)/bpm 12 0 15050 20101 0 FHR / ... UC'. Downloaded 1001.dat and 2001.dat (77 KB each): FHR 0..19300 / 0..19700, all multiples of 25, 380/437 distinct values.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_002826_537541.jsonl`).
