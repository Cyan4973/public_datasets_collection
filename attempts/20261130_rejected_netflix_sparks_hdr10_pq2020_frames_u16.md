# netflix_sparks_hdr10_pq2020_frames_u16

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: Netflix Open Content 'Sparks' (CC BY 4.0): HDR10 1000-nit PQ (SMPTE ST 2084) Rec.2020 4K Mastered Frames, Uncompressed Planar 16-bit RGB TIFF, Native UInt16
- Source: https://opencontent.netflix.com/
- Why it looked promising: see `pipeline/cards/netflix_sparks_hdr10_pq2020_frames_u16.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth: every primary series is compression- and feature-equivalent to an existing family: sparks_hdr10_pq2020_planar_rgb_u16 ~ downstream:venere_nir_hsi_detector_u16 (distance 0.0444, loss +0.018)
- Evidence:
  - 2026-11-30T06:13:24 proposed: {"log": ".data/pipeline/logs/scout_16bit/scout.20261130_055947_281440.jsonl"}
  - 2026-11-30T06:20:11 screened: {"decision": "approve", "reason": "New modality: no PQ/HDR10 display-referred video frames exist at any width, and the host and terms are absent from every layer. CC BY 4.0: I fetched the license file myself; it sits in the sparks/ prefix and covers the open content. Anonymous S3 returns 206 on a on
  - 2026-11-30T06:29:12 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/netflix_sparks_hdr10_pq2020_frames_u16/builder.20261130_062114_998422.jsonl", "cost": 1.5482361999999998}
  - 2026-11-30T06:33:06 download: {"rc": 0, "reason": "", "bytes": 902550546, "log": ".data/pipeline/logs/netflix_sparks_hdr10_pq2020_frames_u16/download.20261130_063204.log"}
  - 2026-11-30T06:41:39 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/netflix_sparks_hdr10_pq2020_frames_u16/builder.20261130_063832_885021.jsonl", "cost": 0.172337}
  - 2026-11-30T07:16:55 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/netflix_sparks_hdr10_pq2020_frames_u16/`, `.data/logs/netflix_sparks_hdr10_pq2020_frames_u16/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably (zlsim.py gate) from the existing families.
