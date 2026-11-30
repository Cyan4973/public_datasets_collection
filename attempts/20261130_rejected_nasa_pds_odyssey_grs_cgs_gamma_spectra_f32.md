# nasa_pds_odyssey_grs_cgs_gamma_spectra_f32

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: 2001 Mars Odyssey Gamma Ray Spectrometer (HPGe) Corrected Gamma Spectra (CGS, PDS4 ody-m-grs-4-cgs-v1): 16384-Channel Gain/Offset/INL-Corrected Per-Pixel (~20 s) Spectra in Two-Hour Products, Native Big-Endian Float32
- Source: https://pds-geosciences.wustl.edu/ody/ody-m-grs-4-cgs-v1/odgc1_xxxx/
- Why it looked promising: see `pipeline/cards/nasa_pds_odyssey_grs_cgs_gamma_spectra_f32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: grs_cgs_corrected_spectrum_f32 ~ downstream:h1_E44 (distance 0.0315, loss -0.001)
- Evidence:
  - 2026-11-30T14:23:23 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261130_140641_061116.jsonl"}
  - 2026-11-30T14:26:47 screened: {"decision": "approve", "reason": "This is a new instrument and modality: a 16k-channel HPGe planetary gamma spectrum. Odyssey GRS has no registry or downstream entry; the only Odyssey family is THEMIS imagery. The SpecUtils gamma rejection was about rights and provenance, which do not apply to an a
  - 2026-11-30T14:56:57 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/nasa_pds_odyssey_grs_cgs_gamma_spectra_f32/builder.20261130_144125_497935.jsonl", "cost": 2.2001176}
  - 2026-11-30T15:08:46 download: {"rc": 0, "reason": "", "bytes": 742239830, "log": ".data/pipeline/logs/nasa_pds_odyssey_grs_cgs_gamma_spectra_f32/download.20261130_150519.log"}
  - 2026-11-30T15:14:00 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/nasa_pds_odyssey_grs_cgs_gamma_spectra_f32/builder.20261130_151124_443545.jsonl", "cost": 0.28380940000000004}
  - 2026-11-30T15:46:34 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/nasa_pds_odyssey_grs_cgs_gamma_spectra_f32/`, `.data/logs/nasa_pds_odyssey_grs_cgs_gamma_spectra_f32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
