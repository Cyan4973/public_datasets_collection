# OpenNeuro ds002778 (UC San Diego Resting-State EEG, Parkinson's Disease and Controls, CC0): BioSemi ActiveTwo DC-Coupled Raw 24-bit Scalp EEG ADC Counts (32 Scalp Channels, 512 Hz, 31.25 nV/LSB) per Recording, Native 24-bit BDF Sign-Extended to Int32

- Candidate id: `openneuro_ds002778_biosemi_rest_eeg_counts_i32`
- Width: int32
- Quantity: Raw BioSemi ActiveTwo ADC counts for the 32 scalp EEG electrodes. Recordings are unreferenced (CMS/DRL), DC-coupled, low-pass 104 Hz, with 1 LSB = 31.25 nV (physical +/-262144 uV maps to digital +/-8388608). Samples carry large per-electrode DC offsets (about -3e5 to -9e5 counts in the probe) with small EEG modulation (about 10-11 bits) on top.
- Source: https://openneuro.org/datasets/ds002778
- Resources: https://s3.amazonaws.com/openneuro.org?list-type=2&prefix=ds002778/, https://s3.amazonaws.com/openneuro.org/ds002778/sub-hc1/ses-hc/eeg/sub-hc1_ses-hc_task-rest_eeg.bdf, https://s3.amazonaws.com/openneuro.org/ds002778/dataset_description.json
- License: CC0
- License evidence: https://s3.amazonaws.com/openneuro.org/ds002778/dataset_description.json
- License quote: "Name": "UC San Diego Resting State EEG Data from Patients with Parkinson's Disease" ... "DatasetDOI": "10.18112/openneuro.ds002778.v1.0.4", "License": "CC0"
- Natural record: One BDF recording, i.e. one subject-session resting-state run (hc sessions plus pd ses-on and ses-off), about 180-200 s. Emit one sample per recording: its 32 scalp channels (Fp1..Cz, header labels 1-32) de-multiplexed from the 1-s data records into channel-major contiguous int32 streams (one homogeneous scalar component; the channels share a single regime). Exclude EXG1-8 (external electrodes) and the Status trigger channel (a flag/proxy).
- Estimated samples: 46
- Estimated primary values: 148,000,000
- Estimated download bytes: 571,309,056
- Estimated primary bytes: 594,000,000
- Decode path: Pure stdlib. Parse the BDF header: 256 B fixed part plus 256 B per signal (ns=41, 192 records of 1 s, 512 samples/record per signal, 24BIT). Each data record holds 41 x 512 little-endian 3-byte two's-complement samples, laid out signal-major within the record. Decode each with int.from_bytes(b[i:i+3],'little',signed=True), or faster with a bytes join of a sign byte plus array('i'). Concatenate per channel across records and write LE int32. Verify the header (ns, labels, digital min/max -8388608/8388607, samples per record 512) and file size = 10752 + nrec*62976 per file.
- Novelty kind: new_source
- Measurement type: scalp_eeg
- Instrument line: biosemi_activetwo_24bit_dc_bdf
- Archive collection: openneuro
- Novelty evidence: novelty.py --url openneuro.org/datasets/ds002778 --terms biosemi bdf ds002778: no recipe, registry or ledger entry for ds002778 or BioSemi. The 'bdf' term only hits the EarthScope Hyperion infrasound channel code BDF, which is unrelated. scalp_eeg exists at 16 bits (chbmit, eeg_physionet) and as one f32 family (openneuro_ds004584, filtered and scaled to float, verdict WEAK). No raw 24-bit DC-coupled EEG integer family exists at any width. grep of datasets/, attempts/dataset_status.tsv and pipeline/candidates.tsv for ds002778: no hits.
- Homogeneity: Single instrument line (BioSemi ActiveTwo, one lab, one montage, 512 Hz, same 24-bit scale and filter on every channel). Only the 32 scalp electrodes are kept. EXG channels (externals, different placement) and the Status channel are excluded. PD on-medication, PD off-medication and control sessions are the same acquisition regime, so all 46 runs belong to one family.
- Risks: (1) Byte-level breadth: large-offset slowly drifting int32 ADC streams could land near seismic_waveform_i32, ta_hyperion_infrasound_bdf_40sps_counts_i32 or ctf275_axial_gradiometer_counts_i32 under Strict v2. Mitigating factors: the huge DC offset with about 11-bit modulation, plus 3-byte native precision. (2) Some channels may be railed or disconnected in some runs (a flat line at a digital extreme). The builder should flag these per sample and must not drop them silently. (3) ~46 samples is modest but uses the whole population. (4) Clinical cohort data is de-identified BIDS on OpenNeuro under CC0, and no personal data is kept.
- Probe evidence: 2026-12-16: S3 listing of ds002778/ shows 46 .bdf files totalling 571,309,056 bytes. One-byte range GET on sub-pd6_ses-on .bdf returned HTTP 206. A header range GET (10,752 B) on sub-hc1 shows: BIOSEMI, 24BIT, 192 records x 1 s, 41 signals (Fp1..Cz, EXG1-8, Status), 512 samples/record, phys +/-262144 uV, dig +/-8388608, 'HP: DC; LP: 104 Hz'. A one-record range GET (62,976 B, record 100) decoded to Fp1 -598059..-595297, ch10 -287081..-285214, Cz -311570..-310839, with max |delta| 154-774 and ~218 distinct low bytes: genuinely beyond the 16-bit range, with full-entropy low bytes. dataset_description.json: License CC0.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_015120_554972.jsonl`).
