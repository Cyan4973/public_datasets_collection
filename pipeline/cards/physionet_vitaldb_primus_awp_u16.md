# VitalDB (PhysioNet, CC BY 4.0): Draeger Primus Anesthesia-Ventilator Airway Pressure (AWP) Waveforms, 62.5 Hz, Native UInt16 ADC Codes from .vital Files

- Candidate id: `physionet_vitaldb_primus_awp_u16`
- Width: uint16
- Quantity: Airway pressure measured by the Draeger Primus anaesthesia workstation during mechanically ventilated surgery. Stored as native uint16 wave codes, hPa = code*0.1064 - 22.0 (gain and offset from the per-track header), at 62.5 Hz.
- Source: https://physionet.org/content/vitaldb/1.0.0/
- Resources: https://physionet.org/files/vitaldb/1.0.0/vital_files/, https://physionet.org/files/vitaldb/1.0.0/vital_files/0003.vital, https://physionet.org/files/vitaldb/1.0.0/SHA256SUMS.txt, https://physionet.org/files/vitaldb/1.0.0/track_names.csv, https://api.vitaldb.net/trks
- License: CC-BY-4.0
- License evidence: https://physionet.org/files/vitaldb/1.0.0/LICENSE.txt
- License quote: Project page: 'License Creative Commons Attribution 4.0 International Public License'. LICENSE.txt begins: 'Creative Commons Attribution 4.0 International Public License ... By exercising the Licensed Rights...'. Access policy: 'Anyone can access the files, as long as they conform to the terms of the specified license.'
- Natural record: One surgical case (.vital file). Its Primus/AWP wave track is decoded from the time-ordered wave packets into one uint16 series per case, about 270k to 700k values (1-3 h at 62.5 Hz).
- Estimated samples: 80
- Estimated primary values: 45,000,000
- Estimated download bytes: 1,300,000,000
- Estimated primary bytes: 90,000,000
- Decode path: Pure stdlib: gzip.open the .vital file, then walk the 'VITA' header (u32 version, u16 header length at offset 8) and the packets (u8 type, u32 length). Type 0 = track info: u16 tid, u8 rec_type, u8 rec_fmt, len-prefixed name and unit, f32 mindisp, f32 maxdisp, u32 color, f32 srate, f64 gain, f64 offset. Type 1 = record: u16 infolen, f64 dt, u16 tid, u32 n, then n samples in rec_fmt. AWP has rec_fmt 6 (uint16). Concatenate the AWP packets of a case in dt order. Validated on case 0003: tid 320 'AWP', fmt 6, srate 62.5, gain 0.1064, offset -22.0, 272,213 samples in 9,074 packets.
- Novelty kind: new_modality
- Measurement type: ventilator_airway_pressure
- Instrument line: Draeger Primus anaesthesia workstation (Vital Recorder capture)
- Archive collection: PhysioNet VitalDB 1.0.0 (Seoul National University Hospital)
- Novelty evidence: No ventilator or airway-pressure waveform appears anywhere in the vocabulary. The nearest type, clinical_monitor_waveform (BIDMC PPG/resp, CHARIS ICP, MIMIC ABP), holds bedside haemodynamic waveforms, not mechanical-ventilation pressure cycles. novelty.py --url on the vitaldb path and --terms vitaldb/airway: 'same host only' (other PhysioNet projects), no term match in recipes, registry, ledger, downstream or downstream_registry.
- Homogeneity: One device (Draeger Primus), one track (Primus/AWP), one unit and code lattice (gain 0.1064 hPa, offset -22) across all cases. Only one track per family; Primus/CO2 is proposed as a separate family. Cases differ only in ventilation settings, which is natural within-regime variability.
- Risks: Poor extraction ratio: about 16 MB average .vital file for about 1-1.5 MB of AWP codes. The whole file must be fetched, and no leaner native-code source exists (the vitaldb.net per-track CSV API gives gain-applied floats). Values are about 10-bit (case 0003: 0-668, 24% >255, baseline ~202-209), so the judge may weigh hollow width; storage is native uint16 though, not widened. Time gaps between packets (monitor disconnects) need a documented policy: concatenate in dt order, or split only at gaps. The builder must skip the few cases without Primus/AWP (6,360 of 6,388 have it according to the api.vitaldb.net/trks index).
- Probe evidence: Directory listing: 6,388 .vital files (0001.vital 21,063,820 B; 0003.vital 6,537,712 B). One-byte range GET on 0100.vital returns 206, Content-Range bytes 0-0/5881080. Downloaded 0003.vital (6.5 MB) and fully parsed it: AWP fmt 6 uint16, 272,213 values, 0% zeros, min 0, max 668. api.vitaldb.net/trks (13.9 MB gz): 6,360 cases list Primus/AWP.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_002826_537541.jsonl`).
