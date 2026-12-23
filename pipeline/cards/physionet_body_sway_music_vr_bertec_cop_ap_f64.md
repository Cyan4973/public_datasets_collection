# Body Sway When Standing and Listening to Music Modified to Reinforce Virtual-Reality Environment Motion (PhysioNet body-sway-music-vr v1.0.0, ODC-By 1.0): Bertec Balance-Plate Anterior-Posterior Center of Pressure CoPy (m, exact 1e-6 decimal lattice, 1000 Hz, with DAQ sample-and-hold repeats), One 60-s Stance Trial (subject x sensory condition) per Sample, Float64

- Candidate id: `physionet_body_sway_music_vr_bertec_cop_ap_f64`
- Width: float64
- Quantity: Anterior-posterior center-of-pressure location (m) from a Bertec balance plate, sampled at 1000 Hz. 28 young adults stood still for 60 s under 12 sensory conditions (eyes closed or open, VR scene static or translating at 0.1 Hz, Mozart's Jupiter unmodified, loudness-modulated at 0.1 or 0.25 Hz, or silence). Values are printed with 6 decimals (micrometre lattice), and about 15-21% of consecutive samples repeat exactly because the acquisition holds samples.
- Source: https://physionet.org/content/body-sway-music-vr/1.0.0/
- Resources: https://physionet.org/files/body-sway-music-vr/1.0.0/, https://physionet.org/files/body-sway-music-vr/1.0.0/SHA256SUMS.txt, https://physionet.org/files/body-sway-music-vr/1.0.0/README.txt
- License: ODC-By 1.0 (Open Data Commons Attribution License)
- License evidence: https://physionet.org/files/body-sway-music-vr/1.0.0/LICENSE.txt
- License quote: # ODC Attribution License (ODC-By) ... The Open Data Commons Attribution License is a license agreement intended to allow users to freely share, modify, and use this Database subject only to the attribution requirements set out in Section 4. (The PhysioNet API reports 'Open Data Commons Attribution License v1.0', doi 10.13026/x32c-cz47. The ethics statement is empty and no DUA is attached.)
- Natural record: One 60-s quiet-stance trial: the CoPy column of one S<n>/<condition>.csv file (28 subjects x 12 conditions, 335 CSV files; S19 ECR was not collected). About 60,000 rows each.
- Estimated samples: 335
- Estimated primary values: 20,100,000
- Estimated download bytes: 1,209,000,000
- Estimated primary bytes: 160,800,000
- Decode path: curl each CSV (SHA256SUMS pins 335 csv; note the lowercase S26/ecr.csv). Python stdlib csv: header 'Time,Fz,Mx,My,CoPx,CoPy'. float() the 6-decimal CoPy token of every row, in file order. Pack as little-endian float64, one sample per trial. Keep exact repeats (they are the source's sample-and-hold behaviour). Reject non-finite values and wrong headers. Time, Fz, Mx, My and CoPx are not emitted.
- Novelty kind: new_quantity
- Measurement type: force_plate_center_of_pressure
- Instrument line: bertec_balance_plate
- Archive collection: physionet.org
- Novelty evidence: novelty.py --terms bertec 'center of pressure' posturography sway: no hits in recipes, registry, ledger or downstream. Grep for 'body-sway-music' in datasets/staging/attempts/pipeline is empty. The vocabulary has force_plate_signal only at 32-bit (figshare_fukuchi_forceplate_c3d_f32) and 16-bit (mendeley_horst_gait_kistler_forceplate_fz_adc_i16), both gait force channels. There is no center-of-pressure / posturography quantity at any width and no force-plate family at 64-bit. The closest 64-bit relative is physionet_gaitpdb_ultraflex_insole_vgrf_f64, an in-shoe force during walking at 100 Hz, which is a different quantity, instrument and dynamics.
- Homogeneity: One instrument (a single Bertec balance plate), one unit (m), one 6-decimal lattice, 1000 Hz, one task (60-s quiet stance), and one component (AP CoP, the primary sway axis the study targets). The 12 sensory conditions are experimental manipulations of the same stance task, not different regimes. ML CoPx, Fz and the moments are siblings or other quantities and are not emitted.
- Risks: The download/keep ratio is about 1/7.5 (six columns of text), but the absolute kept signal is large (~161 MB) and no leaner source exists. Strict v2: zlib 1.8-2.7x and xz 3.4-4.8x put it well outside the saturated noisy-f64 cluster, but it could land near other decimal f64 families. Its exact-repeat structure (~15-20% of steps) and micrometre lattice on a near-constant offset are its distinguishing traits. CoP is computed by the Bertec acquisition from forces and moments (a stable derived instrument output, -My/Fz style), not a raw ADC channel. If the judge prefers a measured channel, Fz (6-decimal N) is the fallback, with similar stats (zlib 1.8-2.2x). It is related to the sister mocap standstill candidate in task only (quiet standing), not in instrument or lattice.
- Probe evidence: One-byte range GET returns 206 for S28/WOR.csv. S1/ECL1.csv is 3,592,800 bytes. SHA256SUMS lists 335 csv files plus S19/ECRNOTCOLLECTED.txt. Headers identical in S1, S9 and S20. Probes of two full trials, S1/ECL1 and S3/WR, 60k rows each. CoPy: 14,553 / 26,475 distinct, repeat-previous 21.5% / 16.5%, f32-exact ~0.01%, zlib 2.38x / 1.80x, xz 4.03x / 3.40x, range 0.072-0.104 m / -0.081 to -0.032 m. CoPx: 8,138 / 9,637 distinct, zlib 2.66x / 2.07x. Fz: 34k / 44k distinct, zlib 2.16x / 1.83x, ~734 N / ~642 N.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_64bit/scout.20261223_103314_451914.jsonl`).
