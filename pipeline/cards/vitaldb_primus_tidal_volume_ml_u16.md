# VitalDB (Seoul National University Hospital, CC BY 4.0): Draeger Primus Anesthesia-Ventilator Measured Tidal Volume (Primus/TV numerics track, about one value per 6 s) of Mechanically Ventilated Surgical Cases, Native Integer mL as UInt16, One Case Track per Sample

- Candidate id: `vitaldb_primus_tidal_volume_ml_u16`
- Width: uint16
- Quantity: Measured tidal volume (mL), the breath-volume numeric that the Draeger Primus anesthesia workstation reports through Vital Recorder (track 'Primus/TV'). The values are integers. Probes show plateaus around the ventilator setting (for example 393-435 mL) with breath-to-breath noise, induction and emergence transients (22-1,729 mL), and occasional repeated values.
- Source: https://vitaldb.net/dataset/
- Resources: https://api.vitaldb.net/trks, https://api.vitaldb.net/<tid>, https://physionet.org/content/vitaldb/1.0.0/
- License: CC BY 4.0
- License evidence: https://vitaldb.net/dataset/
- License quote: The dataset will be released to Users under a Creative Commons Attribution 4.0 International (CC BY 4.0) license (quoted in the accepted datasets/vitaldb_solar8000_etco2_mmhg_u8/manifest.toml; the PhysioNet project API also lists vitaldb 1.0.0 as 'Creative Commons Attribution 4.0 International Public License').
- Natural record: One surgical case's complete Primus/TV numerics track, returned by api.vitaldb.net/<tid> as a 'Time,Primus/TV' CSV (gzip). About 1,650-2,100 values per case in the probes (6.2-6.7 s cadence over the anesthetic).
- Estimated samples: 6,018
- Estimated primary values: 12,000,000
- Estimated download bytes: 60,000,000
- Estimated primary bytes: 24,000,000
- Decode path: curl https://api.vitaldb.net/trks (a 13.9 MB gzip CSV of caseid,tname,tid) and select the 6,018 rows with tname == 'Primus/TV'. Then curl https://api.vitaldb.net/<tid> for each; responses are gzip CSVs of about 8-11 KB. In Python: gzip.decompress, csv rows (time, value), drop empty values (missing samples, recorded in the index), assert the values are integers in 0..65535, and pack them as little-endian uint16 in time order. Time is auxiliary only. Pure stdlib; curl only for network, the same API pattern as the accepted vitaldb_solar8000_etco2_mmhg_u8.
- Novelty kind: new_quantity
- Measurement type: ventilator_tidal_volume
- Instrument line: Draeger Primus anesthesia workstation ventilator (measured tidal volume numerics via Vital Recorder)
- Archive collection: api.vitaldb.net
- Novelty evidence: A grep of datasets/*/manifest.toml, the registry and the ledger for 'Primus/TV', 'VENT_TV' and 'tidal' finds no tidal-volume family (only unrelated ocean-tide recipes). The downstream dataset_registry.csv has VitalDB only as solar8000_etco2_mmhg_u8 (8-bit capnometry) and orchestra_rftn20_rate (32-bit infusion). --type ventilator_tidal_volume gives 0 matches, and --archive api.vitaldb.net only matches vitaldb_orchestra_rftn20_infusion_rate_f32. The one prior 16-bit VitalDB attempt, physionet_vitaldb_primus_awp_u16, was a 62.5 Hz airway-pressure WAVEFORM from .vital files. It was rejected as a Strict-v2 clone of FLIR counts, and its retry_condition asks for bytes that differ measurably. This candidate is a different quantity and process: breath-level ventilation-volume numerics, irregular plateaus at about 0.16 Hz, not a smooth periodic waveform.
- Homogeneity: One device (Draeger Primus), one track (Primus/TV), one unit (integer mL), one cadence (Vital Recorder numerics). Solar8000/VENT_TV, which comes from a different monitor's ventilator interface, is excluded rather than mixed in. All cases come from the same hospital and recording system.
- Risks: This is the main risk: Strict v2 may treat it as generic noisy integer level data. The probes show zlib 1.55-1.82 and delta entropy about 6.4 bits, which may land near other noisy 16-bit integer families (cf. the austin_bluetooth vs nicer PI collision). Its plateau-and-transient structure is its only distinguishing feature. Samples are only about 2,000 values each (well above the 1,000 median floor) and total volume is modest (about 24 MB). The download is 6,018 small API requests, so the builder should throttle and resume, and may cap the count if the API rate-limits. Values usually exceed 255 but are rarely above 2,000 (about 11 bits used).
- Probe evidence: 2026-12-20: /trks downloaded (13,857,879 B gzip; 196 track names), showing Primus/TV in 6,018 cases, Solar8000/VENT_TV in 5,980 and Primus/AWP in 6,360. Two Primus/TV tracks were fetched (tid fc8291...: 8,572 B, 1,655 values, 33-1,729 mL, 279 distinct, dt 6.16 s; tid bec458...: 10,372 B, 2,059 values, 22-1,195 mL, 205 distinct, dt 6.65 s). Every value was integer-valued, and zlib(u16) was 1.55 and 1.82. I also probed Primus/FLOW_O2 and FLOW_AIR but rejected them: they are degenerate (at most 7 distinct values, more than 99.6% repeats, fill-warning material).

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_175803_854051.jsonl`).
