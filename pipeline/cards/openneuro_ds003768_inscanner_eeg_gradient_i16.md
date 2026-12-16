# OpenNeuro ds003768 (CC0, Simultaneous EEG-fMRI During Sleep): Raw In-Scanner BrainAmp MR 32-Channel EEG at 5 kHz with MR Gradient Artifacts Retained, Resting-State Runs, One Complete Electrode Channel per Run, Native Int16 (0.5 uV)

- Candidate id: `openneuro_ds003768_inscanner_eeg_gradient_i16`
- Width: int16
- Quantity: Raw scalp-electrode voltage codes (0.5 uV/LSB) recorded inside a running 3T Siemens MRI scanner, before any gradient or ballistocardiogram correction. The signal is dominated by the MR gradient artifact: large-amplitude (about +-10,000 to 28,000 codes) waveforms that repeat at the slice period (594 samples = 118.8 ms; autocorrelation peak 0.93-0.97), with brain EEG and pulse artifact underneath. Delta entropy 9.7-10.5 bits; zlib 1.18-1.25.
- Source: https://openneuro.org/datasets/ds003768
- Resources: https://s3.amazonaws.com/openneuro.org/ds003768/dataset_description.json, https://s3.amazonaws.com/openneuro.org/ds003768/sub-01/eeg/sub-01_task-rest_run-1_eeg.vhdr, https://s3.amazonaws.com/openneuro.org/ds003768/sub-01/eeg/sub-01_task-rest_run-1_eeg.eeg, https://s3.amazonaws.com/openneuro.org/ds003768/sub-10/eeg/sub-10_task-rest_run-1_eeg.eeg
- License: CC0
- License evidence: https://s3.amazonaws.com/openneuro.org/ds003768/dataset_description.json
- License quote: "License": "CC0", "Name": "Simultaneous EEG and fMRI signals during sleep from humans", "DatasetDOI": "10.18112/openneuro.ds003768.v1.0.0"
- Natural record: One complete electrode channel of one resting-state run: the .eeg file is MULTIPLEXED INT_16 with 32 channels at 5 kHz (200 us). Channels 1-31 are EEG electrodes; channel 32 (ECG) is excluded as a different quantity. Each sample is about 3.2-4M values (~6.4 MB), de-interleaved from the time-major file. The same layout is used by the accepted Vectorview MEG recipe (one complete channel per run).
- Estimated samples: 124
- Estimated primary values: 397,000,000
- Estimated download bytes: 820,000,000
- Estimated primary bytes: 794,000,000
- Decode path: BrainVision triplet. Parse the .vhdr INI (BinaryFormat=INT_16, DataOrientation=MULTIPLEXED, NumberOfChannels=32, SamplingInterval=200, per-channel resolution 0.5 uV). Read the .eeg with array('h') (little-endian), de-interleave channel k as a[k::32], and write each EEG channel as LE int16. Pure stdlib. Download whole .eeg files with curl from the anonymous S3 bucket, pinned by versionId as in the existing OpenNeuro recipes.
- Novelty kind: new_quantity
- Measurement type: inscanner_eeg_gradient_artifact
- Instrument line: brainproducts_brainamp_mr_5khz_siemens_3t
- Archive collection: openneuro
- Novelty evidence: novelty.py --url openneuro.org/datasets/ds003768: no URL match (host only). Term matches are unrelated (gradient = ESO AO WFS gradients). scalp_eeg at 16 bits is chbmit_physionet and eeg_physionet: low-amplitude out-of-scanner EEG with no gradient artifact. No family at any width holds raw simultaneous EEG-fMRI with the MR gradient artifact retained, a strongly periodic, slice-locked, full-range regime. Suggested new measurement_type: inscanner_eeg_gradient_artifact.
- Homogeneity: One amplifier (BrainAmp MR, 0.5 uV, 5 kHz), one scanner protocol, one task (rest, run-1), EEG electrode channels only (ECG excluded). Headers checked identical for sub-01, sub-10 and sub-25 (32 ch, INT_16, 200 us, 0.5 uV). Suggest rest run-1 from 4 subjects (sub-01..04) to stay under ~0.8 GB. Do not mix in the sleep runs (different durations and states) or other EEG-fMRI datasets.
- Risks: The signal is dense and high-entropy (zlib about 1.2), so Strict v2 may still pair it with an audio-like 16-bit family if the 20 features miss the slice periodicity. The transformer gap_compat clause may rescue it. Downloading whole files means about 205-259 MB per run. Human data, but de-identified BIDS CC0 on OpenNeuro, the same basis as the accepted OpenNeuro recipes. The first seconds of each run, before scanning starts, have no artifact; keep runs complete rather than trimming.
- Probe evidence: S3 listing: 254 *_eeg.eeg objects (66 rest, 188 sleep; 33 subjects; 69.8 GB). Rest runs are 196-259 MB (median 203 MB). dataset_description.json fetched (License CC0). vhdr fetched for 3 subjects. Range GETs of 1.28 MB at offset 100 MB (sub-01) and 50 MB (sub-10) decoded as int16: ch0 min -11128 max 9995 std 2525, autocorrelation 0.938 at lag 594; sub-10 ch0 autocorrelation 0.968 at lag 594; the ECG channel spans -26955..30599.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_010704_832322.jsonl`).
