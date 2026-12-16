# VitalDB Open Dataset (SNUH, CC BY 4.0): Fresenius Orchestra TCI Syringe-Pump Remifentanil (20 ug/mL) Infusion Rate Tracks (Orchestra/RFTN20_RATE, mL/h) per Surgical Case, Native Float32

- Candidate id: `vitaldb_orchestra_rftn20_infusion_rate_f32`
- Width: float32
- Quantity: Intraoperative remifentanil infusion rate (mL/h) reported by the Orchestra target-controlled-infusion workstation, about 1-10 s irregular cadence. Values are native float32 on a 0.001 mL/h lattice and form a piecewise-constant, multi-regime trace: an exact-zero idle regime (about 17-54%), bolus/fill plateaus (400-766 mL/h) and frequent small TCI maintenance adjustments.
- Source: https://vitaldb.net/dataset/
- Resources: https://api.vitaldb.net/trks, https://api.vitaldb.net/20244487f787b720508e2453d0d79cc96dd8ddd2
- License: CC-BY-4.0
- License evidence: https://vitaldb.net/dataset/
- License quote: 'The dataset will be released to Users under a Creative Commons Attribution 4.0 International (CC BY 4.0) license' (vitaldb.net/dataset, already cited by the accepted recipe vitaldb_solar8000_etco2_mmhg_u8; the PhysioNet copy is also CC BY 4.0)
- Natural record: One surgical case's complete Orchestra/RFTN20_RATE track (one api.vitaldb.net/<tid> gzip CSV, columns Time and value), emitted as its value column in time order. Probed cases have 4,024-35,324 values (median about 15k). Time stamps may be emitted as auxiliary only.
- Estimated samples: 4,773
- Estimated primary values: 80,000,000
- Estimated download bytes: 470,000,000
- Estimated primary bytes: 320,000,000
- Decode path: curl the track list https://api.vitaldb.net/trks (13.9 MB gzip CSV caseid,tname,tid). Select the 4,773 rows with tname == 'Orchestra/RFTN20_RATE' (one per case) and pin the tids with sizes and checksums. curl each https://api.vitaldb.net/<tid> (gzip CSV, about 30-100 kB). Python gzip+csv parses the value column with float() and packs it with struct '<f'. The printed reprs (e.g. 21.41900062561035) are exact float32 round-trips (100% f32-exact in 6 probed tracks), so the stored f32 equals the device value. Rows with an empty value are skipped and their count recorded. Pure standard library; mirrors the accepted vitaldb_solar8000_etco2_mmhg_u8 download pattern.
- Novelty kind: new_quantity
- Measurement type: infusion_pump_rate
- Instrument line: Fresenius Kabi Orchestra Base Primea target-controlled-infusion workstation (remifentanil 20 ug/mL syringe channel), recorded by Vital Recorder
- Archive collection: api.vitaldb.net
- Novelty evidence: novelty.py --terms infusion/remifentanil returns nothing, and orchestra/tci match only unrelated words. novelty.py --type infusion_pump_rate finds 0 members. The only VitalDB families are the accepted vitaldb_solar8000_etco2_mmhg_u8 (8-bit integer capnometry trend) and the rejected physionet_vitaldb_primus_awp_u16 (ventilator waveform, Strict v2 clone). This candidate uses different source objects (Orchestra pump tracks, distinct tids) and a different process: a drug-delivery actuator rate, piecewise-constant with model-driven step changes. It is not a physiological waveform or a vital-sign trend.
- Homogeneity: One device (Orchestra Base Primea TCI workstation), one drug channel and concentration (remifentanil 20 ug/mL; the RFTN50 50 ug/mL channel is excluded because its scale differs), one unit (mL/h) and one lattice (0.001 mL/h, native f32), with one track per case. The cumulative VOL track and the model-computed CE/CP/CT tracks are excluded: VOL is a dense cumulative curve and CE/CP/CT are simulated concentrations.
- Risks: (1) Not fully f32-hollow, but the f16 round-trip guard sits at about 18-55% per sample, almost all of it exact zeros. Nonzero rates like 21.419 are not f16-representable, so stay under the 0.90 guard. (2) Strict v2 may find run-heavy quantized f32 neighbours. (3) The value lattice is decimal 0.001, so a judge could argue for a fixed-point int32 representation. Values reach about 766,000 milli-mL/h, which uses the upper bytes in either form, but native storage in the .vital file is float32. (4) The api.vitaldb.net objects are a 2023-01-21 snapshot: pin sizes and MD5/ETags as the ETCO2 recipe did. (5) Second recipe from the VitalDB API (different track).
- Probe evidence: api.vitaldb.net/trks downloaded (13,857,879 B gzip, 486,449 rows): 4,773 rows for Orchestra/RFTN20_RATE and 3,512 for PPF20_RATE. Seven RFTN20_RATE tracks fetched (each about 30-110 kB gzip CSV; HEAD returns 200 via the CloudFront/S3 path). Case 2: 4,024 values, 1,109 distinct, 1,215 value changes, 469 zeros, irregular dt (10.01 s and 0.27-0.34 s modes). Six random cases: 13,106-35,324 values, max 400-766.456 mL/h, zero fraction 0.17-0.54, 504-1,655 distinct values, 0 missing, 100% exact f32 round-trip, f16 round-trip 0.18-0.55.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_084659_721151.jsonl`).
