# bia_sbiad1347_nstorm_dstorm_emccd_frames_u16

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: BioImage Archive S-BIAD1347: Nikon N-STORM dSTORM Single-Molecule Blinking Movies of Alexa-647-Labelled MET Receptor (Andor iXon Ultra 897 EMCCD, EM Gain 200, 50 ms), Raw Frame Prefixes, Native UInt16
- Source: https://www.ebi.ac.uk/biostudies/BioImages/studies/S-BIAD1347
- Why it looked promising: see `pipeline/cards/bia_sbiad1347_nstorm_dstorm_emccd_frames_u16.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: met_dstorm_emccd_frames_u16 ~ local:mast_jwst_nircam_sw_uncal_ramps_u16:nircam_sw_full_medium8_uncal_ramp_dn_u16 (distance 0.0315, loss +0.010)
- Evidence:
  - 2026-11-30T01:38:23 proposed: {"log": ".data/pipeline/logs/scout_16bit/scout.20261130_010954_592224.jsonl"}
  - 2026-11-30T01:42:01 screened: {"decision": "approve", "reason": "A new regime: raw EMCCD single-molecule blinking movies, with a high EM-gain baseline, multiplicative noise and sparse PSFs. novelty.py found no recipe, registry or downstream match. Its stats differ from the BBBC widefield, space-camera and two-photon families. I
  - 2026-11-30T02:15:47 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/bia_sbiad1347_nstorm_dstorm_emccd_frames_u16/builder.20261130_015129_749373.jsonl", "cost": 4.031173}
  - 2026-11-30T03:04:44 download: {"rc": 0, "reason": "", "bytes": 551511770, "log": ".data/pipeline/logs/bia_sbiad1347_nstorm_dstorm_emccd_frames_u16/download.20261130_025533.log"}
  - 2026-11-30T03:14:11 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/bia_sbiad1347_nstorm_dstorm_emccd_frames_u16/builder.20261130_030652_516433.jsonl", "cost": 0.3645788}
  - 2026-11-30T03:36:15 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/bia_sbiad1347_nstorm_dstorm_emccd_frames_u16/`, `.data/logs/bia_sbiad1347_nstorm_dstorm_emccd_frames_u16/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
