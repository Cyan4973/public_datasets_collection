# MMS-1 FPI Dual Electron Spectrometer (DES) Fast-Survey Level-2 3-D Electron Velocity Distribution Functions (32 energy x 16 polar x 32 azimuth phase-space density, 4.5 s), Native Float32 CDF

- Candidate id: `spdf_mms1_fpi_des_fast_dist_f32`
- Width: float32
- Quantity: Electron phase-space density f(E, theta, phi) in s^3/cm^6, variable mms1_des_dist_fast [32 phi x 16 theta x 32 energy] per 4.5 s record. Spans about 10 decades (probe: 3.4e-35 to 7.5e-25) with about 2% exact zeros in the electron product.
- Source: https://spdf.gsfc.nasa.gov/pub/data/mms/mms1/fpi/fast/l2/des-dist/
- Resources: https://gov-nasa-hdrl-data1.s3.amazonaws.com/?list-type=2&prefix=spdf/cdaweb/data/mms/mms1/fpi/fast/l2/des-dist/2019/, https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/mms/mms1/fpi/fast/l2/des-dist/2017/07/mms1_fpi_fast_l2_des-dist_20170703000000_v3.4.0.cdf, https://api.datacite.org/dois/10.48322/cygs-gx59
- License: CC0-1.0
- License evidence: https://api.datacite.org/dois/10.48322/cygs-gx59
- License quote: DataCite record 10.48322/cygs-gx59 ('MMS 1 Fast Plasma Investigation, Dual Electron Spectrometer (FPI, DES) Instrument Distributions, Level 2 (L2), Fast Mode, 4.5 s Data') has rightsIdentifier 'cc0-1.0'. The NASA science data license page (https://science.data.nasa.gov/about/license) says data from NASA-led missions 'including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero' and 'There are no restrictions on the usage of these data.'
- Natural record: One fast-survey segment CDF file (one burst-free fast-mode telemetry segment, typically 2 h and about 1,600 records, but often shorter). Primary sample = the complete mms1_des_dist_fast variable of that file (records x 16,384 float32). mms1_des_disterr_fast and the other variables are excluded.
- Estimated samples: 25
- Estimated primary values: 130,000,000
- Estimated download bytes: 1,100,000,000
- Estimated primary bytes: 520,000,000
- Decode path: Pure stdlib. The CDF v3 IBMPC zVariables use per-variable GZIP (CPR cType 5) in CVVR records. These are exactly what the accepted datasets/rbsp_ect_rept_l3_pitch_angle_electron_flux_f64/scripts/cdfrange.py reads, and my probe used that reader unchanged except for one quirk: the object is 16 bytes longer than the GDR eof (MD5 checksum trailer), so the eof==size check must allow size-16. Probe: listed all 19 zVariables, inflated one CVVR leaf of mms1_des_dist_fast and got 16,384 finite LE float32 values.
- Novelty kind: new_quantity
- Measurement type: plasma_velocity_distribution
- Instrument line: MMS FPI Dual Electron Spectrometer (top-hat electrostatic analyzers)
- Archive collection: NASA SPDF CDAWeb (HDRL S3 mirror)
- Novelty evidence: There is no plasma velocity-distribution-function family at any width. The vocabulary has space_plasma_particle_counts (FAST ESA raw u8 count codes), energetic_particle_flux (RBSP REPT f64 pitch-angle flux) and space_plasma_drift (ICON f64), but nothing for a calibrated 3-D phase-space density. novelty.py --url on the SPDF MMS path matches other SPDF missions only (same host). No 'fpi', 'des-dist' or 'mms1' terms appear in the registry or ledger. MMS has never been mined.
- Homogeneity: One spacecraft (MMS1), one sensor (DES), one mode (fast survey 4.5 s), one variable, one unit (s^3/cm^6), one file version (v3.4.0). Exclude DIS (ions): the probe showed 69% zeros there, a different regime. Exclude burst mode (30 ms, much lower counts). Spread files across mission phases 2015-2024 (dayside and tail seasons). All are the same instrument product.
- Risks: (1) Size: full 2-h files hold about 100 MB of dist each, so pick about 25 shorter segment files (<60 MB; 116 of 1,000 files in 2019 are under 60 MB) or bound to about 10 full files. Do not tile within files. (2) The MD5 trailer needs a small tolerance in the reader. (3) Possible byte similarity to other wide-dynamic-range f32 families, including the EMFISIS PSD candidate in this batch, but the 3-D angular/energy structure and steep power-law fall-off are distinctive. (4) About 2% zeros, not dominant.
- Probe evidence: An S3 list-type=2 listing works (v3.4.0 files, sizes 12.9 MB to 191 MB). Remote range-parsed header of mms1_fpi_fast_l2_des-dist_20170703000000_v3.4.0.cdf (12,917,214 B): mms1_des_dist_fast dtype 21 (FLOAT), dims [32,16,32], 109 records, GZIP-compressed. One decoded record: 16,384 values, zero fraction 0.0197, min 3.40e-35, median 2.67e-29, max 7.53e-25. Compressed leaf is about 59 KB for 64 KB raw, so the data are high-entropy. DataCite cc0-1.0 confirmed.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_094845_706307.jsonl`).
