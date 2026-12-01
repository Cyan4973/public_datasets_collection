# bia_sbiad3694_imc_kidney_ion_counts_f32

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: BioImage Archive S-BIAD3694: Raw Imaging Mass Cytometry (Standard BioTools Hyperion) of Human Kidney Biopsies, 35-Channel Per-Pixel Metal-Isotope Ion Counts (steinbock img stacks), Native Float32 TIFF
- Source: https://www.ebi.ac.uk/biostudies/BioImages/studies/S-BIAD3694
- Why it looked promising: see `pipeline/cards/bia_sbiad3694_imc_kidney_ion_counts_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: imc_ion_counts_f32 ~ downstream:h1_dx44 (distance 0.0362, loss +0.006)
- Evidence:
  - 2026-11-30T18:23:56 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261130_180534_390386.jsonl"}
  - 2026-11-30T18:25:46 screened: {"decision": "approve", "reason": "New modality (imaging mass cytometry). No novelty hits in recipes, registry or downstream; the only BIA siblings are FLIM u16 and MINFLUX f64. I confirmed CC0 on the study API. A one-byte range GET on Batch1_007.tiff returned 206. bia_filelist_all.tsv (1030 rows) l
  - 2026-11-30T18:45:38 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/bia_sbiad3694_imc_kidney_ion_counts_f32/builder.20261130_182547_371755.jsonl", "cost": 3.8880217999999998}
  - 2026-11-30T18:57:16 download: {"rc": 0, "reason": "", "bytes": 798572167, "log": ".data/pipeline/logs/bia_sbiad3694_imc_kidney_ion_counts_f32/download.20261130_185031.log"}
  - 2026-11-30T18:59:22 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/bia_sbiad3694_imc_kidney_ion_counts_f32/builder.20261130_185717_642721.jsonl", "cost": 0.33883440000000004}
  - 2026-11-30T19:12:10 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/bia_sbiad3694_imc_kidney_ion_counts_f32/`, `.data/logs/bia_sbiad3694_imc_kidney_ion_counts_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
