# dataverse_endometriosis_maldi_tof_msi_profile_f32

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: Harvard Dataverse XDGOI2 (Endometriosis MSI Replication Data, CC0): Bruker flex-Series MALDI-TOF Linear-Mode Intact-Protein Mass Spectrometry Imaging, Continuous Profile Spectra (55,141 Channels, m/z 2,000-24,000) per Tissue Section, Native Float32 imzML/ibd
- Source: https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/XDGOI2
- Why it looked promising: see `pipeline/cards/dataverse_endometriosis_maldi_tof_msi_profile_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: intact_protein_profile_intensity_f32 ~ local:openneuro_ds003097_aomic_cortical_thickness_f32:aomic_cortical_thickness_f32 (distance 0.0488, loss +0.021)
- Evidence:
  - 2026-11-30T16:30:26 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261130_160941_350418.jsonl"}
  - 2026-11-30T16:32:47 screened: {"decision": "approve", "reason": "New modality: no local or downstream mass-spectrometry-imaging family. novelty.py terms (imzML/MALDI/endometriosis/XDGOI2) match nothing, and URL hits are only unrelated Dataverse recipes on the same host. I checked the license in the dataset JSON myself: CC0 1.0,
  - 2026-11-30T16:48:28 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/dataverse_endometriosis_maldi_tof_msi_profile_f32/builder.20261130_163932_337588.jsonl", "cost": 2.0625064000000006}
  - 2026-11-30T16:50:02 download: {"rc": 0, "reason": "", "bytes": 952366889, "log": ".data/pipeline/logs/dataverse_endometriosis_maldi_tof_msi_profile_f32/download.20261130_164828.log"}
  - 2026-11-30T17:15:49 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/dataverse_endometriosis_maldi_tof_msi_profile_f32/builder.20261130_170123_400790.jsonl", "cost": 0.4021076}
  - 2026-11-30T17:46:39 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/dataverse_endometriosis_maldi_tof_msi_profile_f32/`, `.data/logs/dataverse_endometriosis_maldi_tof_msi_profile_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
