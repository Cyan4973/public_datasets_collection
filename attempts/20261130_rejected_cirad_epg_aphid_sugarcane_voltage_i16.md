# cirad_epg_aphid_sugarcane_voltage_i16

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: CIRAD Dataverse 5X2RPG: Raw Electrical Penetration Graph (EPG) Recordings of Sugarcane Aphid (Melanaphis sacchari) Stylet Feeding on Sugarcane, Giga-8 DC Amplifier + NI-DAQ 16-bit at 100 Hz, Native ADC Codes as Int16
- Source: https://dataverse.cirad.fr/dataset.xhtml?persistentId=doi:10.18167/DVN1/5X2RPG
- Why it looked promising: see `pipeline/cards/cirad_epg_aphid_sugarcane_voltage_i16.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: epg_voltage_codes_i16 ~ local:aind_bci_2p_scanimage_trials_i16:bci_2p_trial_movie_i16 (distance 0.0404, loss -0.005)
- Evidence:
  - 2026-11-30T02:32:10 proposed: {"log": ".data/pipeline/logs/scout_16bit/scout.20261130_021256_682690.jsonl"}
  - 2026-11-30T02:33:59 screened: {"decision": "approve", "reason": "New modality (insect-plant electrical penetration graph). No novelty hits anywhere. The Dataverse JSON shows CC BY 4.0, all 34 files unrestricted, and an anonymous range GET returned 206. An independent probe of a second file (28712) gave 11,492 values with 0 off t
  - 2026-11-30T03:06:51 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/cirad_epg_aphid_sugarcane_voltage_i16/builder.20261130_025845_019342.jsonl", "cost": 1.76809}
  - 2026-11-30T03:38:37 download: {"rc": 0, "reason": "", "bytes": 1529898518, "log": ".data/pipeline/logs/cirad_epg_aphid_sugarcane_voltage_i16/download.20261130_033736.log"}
  - 2026-11-30T03:42:25 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/cirad_epg_aphid_sugarcane_voltage_i16/builder.20261130_034005_781103.jsonl", "cost": 0.2215574}
  - 2026-11-30T04:01:40 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/cirad_epg_aphid_sugarcane_voltage_i16/`, `.data/logs/cirad_epg_aphid_sugarcane_voltage_i16/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
