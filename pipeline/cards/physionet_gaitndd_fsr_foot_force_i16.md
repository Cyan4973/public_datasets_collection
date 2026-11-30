# PhysioNet Gait in Neurodegenerative Disease Database (gaitndd): Raw Force-Sensitive-Resistor Under-Foot Force Signals (Left/Right, 300 Hz, 5-min Walks), Native 12-bit WFDB Format-212 Codes as Int16

- Candidate id: `physionet_gaitndd_fsr_foot_force_i16`
- Width: int16
- Quantity: Raw under-foot force from shoe-insole force-sensitive resistors (output roughly proportional to vertical force) during 5-minute overground walks. Native signed 12-bit ADC codes (WFDB format 212, observed -1826..37 with smooth stance/swing cycles), one left and one right signal per subject.
- Source: https://physionet.org/content/gaitndd/1.0.0/
- Resources: https://physionet.org/files/gaitndd/1.0.0/RECORDS, https://physionet.org/files/gaitndd/1.0.0/SHA256SUMS.txt, https://physionet.org/files/gaitndd/1.0.0/als1.hea, https://physionet.org/files/gaitndd/1.0.0/als1.let, https://physionet.org/files/gaitndd/1.0.0/als1.rit
- License: Open Data Commons Attribution License v1.0 (ODC-By 1.0)
- License evidence: https://physionet.org/content/gaitndd/1.0.0/
- License quote: Access Policy Anyone can access the files, as long as they conform to the terms of the specified license. License Open Data Commons Attribution License v1.0
- Natural record: One foot-force signal file (record.let or record.rit) of one subject's walk. 64 records (15 PD, 20 HD, 13 ALS, 16 controls) x 2 feet = 128 samples of ~90,000 values (300 Hz x 300 s).
- Estimated samples: 128
- Estimated primary values: 11,500,000
- Estimated download bytes: 17,500,000
- Estimated primary bytes: 23,000,000
- Decode path: WFDB format 212 (pure stdlib): every 3 bytes hold two 12-bit samples, a = b0 | (b1 & 0x0F) << 8 and b = b2 | (b1 & 0xF0) << 4, sign-extended at 2048. The .hea header gives format 212, gain 3000, 12-bit resolution, and checksum/initial value for verification. The value -2048 (WFDB invalid) is documented as missing. Verified on als1.let: 90,000 values, -1826..37, 1833 distinct levels.
- Novelty kind: new_quantity
- Measurement type: plantar_force_sensor_signal
- Instrument line: fsr_insole_footswitch_300hz
- Archive collection: physionet_gaitndd
- Novelty evidence: novelty.py --url: same host only (19 PhysioNet recipes, none gaitndd). Terms gaitndd/footswitch have no matches in recipes, registry or ledger. The only force-type family is figshare_fukuchi_forceplate_c3d_f32 (32-bit lab force-platform analog matrices), and no 16-bit gait force signal exists locally or downstream. The Fukuchi i16 attempt was rejected because those C3D files are float.
- Homogeneity: One database, one sensor type (FSR insoles), one acquisition setup, 300 Hz, 12-bit format 212 at the same gain for all records. Left and right feet are the same quantity. The disease groups are cohorts of the same measurement, not different regimes.
- Risks: Small family (~23 MB primary): it clears the floors with the whole population taken, but adds modest volume. The smooth, slowly varying 12-bit signals might be compression-close to existing smooth clinical waveforms (CHARIS ICP i16, BIDMC respiration i16). This is clinical gait rather than sports. It is the only biomechanics candidate this round that passed the native-16-bit and license checks.
- Probe evidence: Listing of physionet.org/files/gaitndd/1.0.0/ shows .hea/.let/.rit/.ts per record. RECORDS has 64 lines. als1.hea: 'als1 2 300 90000', with signals als1.let/als1.rit '212 3000 12 0 ...' left-foot/right-foot. Fetched als1.let (131.8 KB) and decoded 90,000 samples in -1826..37. The content page states the ODC-By 1.0 license and that the raw data were obtained using force-sensitive resistors, with output roughly proportional to the force under the foot.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_084321_404694.jsonl`).
