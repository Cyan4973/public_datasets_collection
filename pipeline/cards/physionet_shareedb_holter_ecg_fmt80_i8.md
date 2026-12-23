# PhysioNet SHAREE Database v1.0.0 (Smart Health for Assessing the Risk of Events via ECG; Melillo et al., ODC-By 1.0): 24-h Holter ECG of 139 Hypertensive Outpatients Recorded Natively at 8 Bits (WFDB format 80, 128 Hz, 35 codes/mV), First Stored Lead (III) Only, One Complete Record per Sample, Every 4th of the 139 Records (about 35), Int8

- Candidate id: `physionet_shareedb_holter_ecg_fmt80_i8`
- Width: int8
- Quantity: Ambulatory Holter electrocardiogram amplitude: the native WFDB format-80 8-bit digital value of the first stored lead. Decoded sample = byte - 128 (offset binary), gain 35 adu/mV, baseline -5. 128 Hz, about 21-24 h per record.
- Source: https://physionet.org/content/shareedb/1.0.0/
- Resources: https://physionet-open.s3.amazonaws.com/shareedb/1.0.0/RECORDS, https://physionet-open.s3.amazonaws.com/shareedb/1.0.0/01911.hea, https://physionet-open.s3.amazonaws.com/shareedb/1.0.0/01911.dat
- License: Open Data Commons Attribution License v1.0 (ODC-By 1.0)
- License evidence: https://physionet.org/content/shareedb/1.0.0/
- License quote: License: Open Data Commons Attribution License v1.0 (PhysioNet project page, Files section: 'Anyone can access the files, as long as they conform to the terms of the specified license.')
- Natural record: One complete 24-h Holter recording (one .dat), lead 1 of 3 (the first stored signal) de-interleaved, about 10.3M samples.
- Estimated samples: 35
- Estimated primary values: 360,000,000
- Estimated download bytes: 1,080,000,000
- Estimated primary bytes: 360,000,000
- Decode path: curl the .hea headers and .dat files from physionet-open S3 (01911.dat is 30,966,144 bytes = 3 x 10,322,048 samples). Parse the .hea in pure Python and require every signal to be fmt 80, 3 signals, 128 Hz. De-interleave the 3-byte frames, take byte[0::3] of each frame and store (b - 128) as int8. Verify that the sample count equals the header's sample count. The header's other leads (V3, V5) are not emitted, as one representative of the symmetric sibling leads. Every 4th record of RECORDS (139 lines) keeps the output around 360 MB, within the 1 GB cap.
- Novelty kind: new_source
- Measurement type: surface_biopotential
- Instrument line: 8-bit 128 Hz 3-lead ambulatory Holter recorder (SHAREE, Federico II Naples hypertensive cohort)
- Archive collection: physionet-open.s3.amazonaws.com/shareedb/1.0.0
- Novelty evidence: A scan of all 268 physionet-open database slugs (first record header per DB) found shareedb as the ONLY open PhysioNet database stored in native 8-bit WFDB format 80. novelty.py --url https://physionet.org/content/shareedb/1.0.0/ --terms sharee holter: no same_path match (same host only), and no 'sharee' hit in recipes, registry, ledger or downstream. The 'holter' term only hits the 16-bit RR-interval recipe. The only 8-bit ECG in the corpus, mitbih_arrhythmia_u8, is a local requantization of 12-bit 360 Hz MIT-BIH data (((s+2048)>>4), about 12.5 codes/mV). SHAREE is a genuine 8-bit acquisition at a different rate and resolution (128 Hz, 35 codes/mV, ambulatory 24 h with activity artefacts).
- Homogeneity: One database, one Holter system and protocol, identical headers (fmt 80, gain 35(-5)/mV, 8-bit ADC, 128 Hz). One lead position per series (first stored signal, lead III in the probed record). The builder should check that the description field of signal 0 is the same lead across the chosen records and pin the record list, excluding any with a different lead order.
- Risks: ECG is a known modality (surface_biopotential) and the priorities warn against smooth biopotential waveforms. A Strict v2 collision with mitbih_arrhythmia_u8 is possible, but the 128 Hz rate and 35 codes/mV give clearly different statistics. Probe of 100k samples per lead from 01911.dat: 51-63 distinct codes, H0 3.4-3.8 bits, first-difference entropy 2.8-3.1 bits, zlib-9 ratio 2.5-2.8. A >>4 requantized 360 Hz signal is much smoother. Pick lead 0 only and do not add sibling leads. The download keeps only 1/3 of the bytes (interleaved 3 leads); acceptable at about 1.1 GB.
- Probe evidence: curl physionet-open S3: shareedb/1.0.0/RECORDS has 139 lines. 01911.hea reads '01911 3 128 10322048 12:20:53' with signal lines '01911.dat 80 35(-5)/mV 8 0 0 -5979 0 III', '... V3', '... V5'. HEAD of 01911.dat gives Content-Length 30966144 (= 3 x 10,322,048). A range GET of bytes 3,000,000-3,299,999 decoded as offset binary gave lead III values -14..48, V3 -25..27, V5 -15..41, H0 3.84/3.42/3.80 bits and delta entropy 3.07/2.78/2.79 bits. The license on the project page is ODC-By v1.0.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_8bit/scout.20261222_235117_999551.jsonl`).
