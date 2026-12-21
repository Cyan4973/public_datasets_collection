# fcc_mba_samknows_dns_lookup_rtt_us_u32

- Date: 2026-12-21
- Status: rejected
- Candidate dataset: FCC Measuring Broadband America (SamKnows Whitebox) Raw Fixed-Broadband Release, March 2022: Per-Lookup DNS Resolution Time (curr_dns.csv 'rtt', integer microseconds) of US Residential Whitebox Units, One Whitebox Unit-Month per Sample, UInt32
- Source: https://data.fcc.gov/download/measuring-broadband-america/2022/
- Why it looked promising: see `pipeline/cards/fcc_mba_samknows_dns_lookup_rtt_us_u32.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth (Strict v2): every primary series is feature- and compression-equivalent to an existing family: dns_lookup_rtt_us_u32 ~ local:digitraffic_tms_lamraw_vehicle_time_gap_ms_u32:tms_vehicle_time_gap_ms_u32 (fdist 0.1225, d_bf 0.0334, c_top3 0.0334, gap 0.03% vs 0.34%)
- Evidence:
  - 2026-12-21T14:25:49 proposed: {"log": ".data/pipeline/logs/scout_32bit/scout.20261221_140012_381121.jsonl"}
  - 2026-12-21T14:26:54 screened: {"decision": "approve", "reason": "New quantity: client-side DNS resolution time in integer microseconds. The local corpus and the downstream mirror have no DNS-latency family. The only related recipe is the accepted sibling fcc_mba_samknows_webget_throughput_u32, which uses a different archive (202
  - 2026-12-21T14:36:59 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/fcc_mba_samknows_dns_lookup_rtt_us_u32/builder.20261221_142655_769907.jsonl", "cost": 2.044527}
  - 2026-12-21T14:37:31 download: {"rc": 0, "reason": "", "bytes": 360019450, "log": ".data/pipeline/logs/fcc_mba_samknows_dns_lookup_rtt_us_u32/download.20261221_143700.log"}
  - 2026-12-21T14:47:24 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/fcc_mba_samknows_dns_lookup_rtt_us_u32/builder.20261221_143732_697375.jsonl", "cost": 0.41839}
  - 2026-12-21T14:53:45 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/fcc_mba_samknows_dns_lookup_rtt_us_u32/`, `.data/logs/fcc_mba_samknows_dns_lookup_rtt_us_u32/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably under Strict v2 (NumericFeaturesV2 + depth-3 OpenZL codec profile) from all existing families.
