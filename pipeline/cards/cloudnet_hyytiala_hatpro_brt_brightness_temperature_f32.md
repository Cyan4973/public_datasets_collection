# ACTRIS Cloudnet Hyytiälä RPG-HATPRO Microwave Radiometer Raw Daily .BRT Files: 14-Channel K-/V-Band Sky Brightness Temperatures at 1 Hz, Native Float32

- Candidate id: `cloudnet_hyytiala_hatpro_brt_brightness_temperature_f32`
- Width: float32
- Quantity: Calibrated microwave sky brightness temperatures (K) from a ground-based RPG-HATPRO passive radiometer: 7 K-band water-vapour channels (22.24-31.4 GHz) and 7 V-band oxygen channels (51.26-58.0 GHz), one record per second.
- Source: https://cloudnet.fmi.fi/search/data?site=hyytiala&instrument=hatpro
- Resources: https://cloudnet.fmi.fi/api/raw-files?site=hyytiala&instrument=hatpro&dateFrom=2024-07-01&dateTo=2024-07-31, https://cloudnet.fmi.fi/api/download/raw/2edd9b85-2e51-4627-b4a1-575c056b2bd5/240710.BRT
- License: CC BY 4.0 (Cloudnet portal-wide data licence)
- License evidence: https://docs.cloudnet.fmi.fi/
- License quote: License: Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence.
- Natural record: One daily .BRT file: all Tb records, 14 channels interleaved per record as stored (about 73,325 records x 14 = 1.03 M float32, 4.1 MB).
- Estimated samples: 60
- Estimated primary values: 61,000,000
- Estimated download bytes: 285,000,000
- Estimated primary bytes: 245,000,000
- Decode path: Trivial stdlib struct parse. Header: code 666000, n_records i32, timeref i32, n_freq=14, freqs f32[14], Tb min f32[14], Tb max f32[14] (184 bytes). Each 65-byte record is time u32, rain flag u8, Tb f32[14], angle f32. Emit Tb only. Probe parse of 240710.BRT: 73,325 records, Tb values 18-290 K with mK-level noise, sizes matching exactly.
- Novelty kind: new_modality
- Measurement type: microwave_radiometer_brightness_temperature
- Instrument line: rpg_hatpro_g5_radiometer
- Archive collection: cloudnet.fmi.fi/api/raw-files
- Novelty evidence: No passive microwave radiometer family is in the vocabulary. The closest types are ir_sounder_radiance_spectrum (orbital CrIS infrared) and met_station_obs (in-situ). novelty.py shows only the cloudnet.fmi.fi host shared with the chm15k ceilometer recipe.
- Homogeneity: One radiometer at one site, one file format, fixed channel set and units (K). Two consecutive months (e.g. Jul-Aug 2024, 31 BRT files per month, about 143 MB per month) give a coherent set. Do not mix other sites' HATPROs, which have different calibrations and channel sets.
- Risks: Same archive as the RPG Doppler-spectra candidate (different instrument and quantity); the screener may want only one Cloudnet raw candidate per batch. The 14-channel interleaved Tb series is smooth with noise and could fingerprint close to existing f32 met or temperature-like families; it is weaker on byte novelty than the other three. Rain-flagged records (wet radome) are real data but a different regime; the builder may keep them or document them. The licence is portal-wide, not raw-file specific.
- Probe evidence: API lists 7 HATPRO raw files for 2024-07-10 (LPR, BRT, HKD, MET, IRT, LWP, BLB). The whole 240710.BRT (4,766,309 bytes) was fetched and parsed: header code 666000, 73,325 records, 14 freqs 22.24..58.0 GHz, record size 65 B exactly. First record Tb 34.4, 33.6, 29.6, 22.7, 20.5, 18.4, 18.0, 108.3, 149.4, 251.3, 279.7, 284.8, 285.3, 285.4 K. July 2024: 31 BRT files, 142,883,894 bytes.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_084644_996848.jsonl`).
