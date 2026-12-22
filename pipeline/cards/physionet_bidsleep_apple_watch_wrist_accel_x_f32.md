# PhysioNet BIDSleep (ODC-By 1.0): multi-night home sleep recordings from a consumer Apple Watch (custom WatchOS app via CoreMotion). Wrist accelerometer x axis in g, exact 2^-16 g dyadic lattice, about 50-60 Hz. One complete night (motion.csv) per sample, first night of each subject. Float32 (exact).

- Candidate id: `physionet_bidsleep_apple_watch_wrist_accel_x_f32`
- Width: float32
- Quantity: Wrist acceleration along the watch x axis (g), as published in motion.csv. Every probed value is an exact multiple of 2^-16 g, so float32 holds it losslessly. Sleep posture gives a slowly varying gravity projection with few-LSB noise, interrupted by sparse movement bursts.
- Source: https://physionet.org/content/bidsleep-dataset/1.0.1/
- Resources: https://physionet.org/files/bidsleep-dataset/1.0.1/, https://physionet.org/files/bidsleep-dataset/1.0.1/SHA256SUMS.txt, https://physionet.org/files/bidsleep-dataset/1.0.1/Bidslab00/1/motion.csv
- License: Open Data Commons Attribution License v1.0 (ODC-By 1.0)
- License evidence: https://physionet.org/files/bidsleep-dataset/1.0.1/LICENSE.txt
- License quote: LICENSE.txt: '# ODC Attribution License (ODC-By)'. The PhysioNet API lists bidsleep-dataset 1.0.1 with license 'Open Data Commons Attribution License v1.0' and access_policy 'Open'.
- Natural record: One night's motion.csv (one subject-night of continuous Apple Watch recording, about 1.4-1.7M samples per axis). Only the x column is emitted, as one scalar series.
- Estimated samples: 30
- Estimated primary values: 47,000,000
- Estimated download bytes: 3,150,000,000
- Estimated primary bytes: 188,000,000
- Decode path: download.sh: curl the first-night motion.csv of 30 pinned subjects (87-118 MB each, checked against SHA256SUMS.txt, resumable). build: csv parse, then float(x). Assert x*65536 is an integer and struct.pack('<f') round-trips exactly, otherwise fail. Write little-endian float32 in file order. Timestamps and y/z are not primary. Optionally pin one sampling rate (50 vs 60 Hz both occur).
- Novelty kind: new_source
- Measurement type: ambulatory_body_worn_accelerometry
- Instrument line: Apple Watch (CoreMotion accelerometer via the custom BIDSleep WatchOS app), wrist-worn, home sleep
- Archive collection: physionet.org
- Novelty evidence: The corpus has no consumer-smartwatch (Apple Watch) accelerometry and no wrist accelerometry at 32-bit. Existing wrist accel: GENEActiv i16, Empatica E4 i8. Body-worn: DynaPort lower-back i16. 32-bit inertial families are structural/seismic (luh_lumo tower f32, seismic i32, DAS f32). novelty.py URL: PhysioNet host only, bidsleep-dataset never used. Terms 'apple watch' have no hits.
- Homogeneity: One device family and app, one axis, one unit (g), one lattice (2^-16 g, verified on 5 subjects plus 26,971 mid-file values: 0 off-lattice, 100% float32-exact, 900 distinct). Sampling rate differs by subject (dt 0.0167 s vs 0.020 s). Pin one rate or document both. One night per subject avoids near-duplicate nights.
- Risks: Strict v2 risk is moderate. Dyadic-lattice f32 with a near-constant exponent resembles 16-bit-PCM-as-float or integer-valued-float families, so a collision is possible after the build. Only about 1/4 of each CSV is kept, and the download is about 3.1 GB for about 190 MB of output, which caps subjects at about 30 under the 5 GB cap. The values are published as decimal text of a double, so float32 relies on proven exactness rather than a native float32 container.
- Probe evidence: Directory listing: 47 subject folders, each night with hr.csv, labels.mat, motion.csv. SHA256SUMS.txt lists 253 motion.csv files. HEAD with -L: Bidslab00/1 103,763,554 B; Bidslab01/1 118,207,234; Bidslab10/3 109,297,487; Bidslab17/2 87,153,500. 2 MB mid-file range of Bidslab00/1/motion.csv: header 'Timestamp,x,y,z'; 26,971 rows, x range 0.1335-0.2095 g, 0 off-lattice, all float32-exact, 900 distinct, 0.6% repeats of the previous value, median dt 0.0201 s. Head ranges on 5 subjects: lattice 2^-16 everywhere, dt 0.0167 or 0.020 s.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_32bit/scout.20261221_182339_518328.jsonl`).
