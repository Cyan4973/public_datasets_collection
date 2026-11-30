# Fintraffic Digitraffic Road TMS (LAM) Raw Per-Vehicle Records: Inductive-Loop Spot Speed of Every Passing Vehicle (integer km/h) per Station-Day, Finnish Road Network 2024, UInt8

- Candidate id: `digitraffic_tms_lamraw_vehicle_speed_u8`
- Width: uint8
- Quantity: Spot speed (km/h, integer) of each individual vehicle measured by the induction loops of a roadside traffic-measurement (TMS/LAM) station, in passing order over one day; only rows with faulty=0 (valid speeds 2..198 km/h per the documented faulty rule) are kept.
- Source: https://www.digitraffic.fi/en/road-traffic/lam/
- Resources: https://tie.digitraffic.fi/api/tms/v1/history/raw/lamraw_101_24_100.csv, https://tie.digitraffic.fi/api/tms/v1/history/raw/lamraw_116_24_150.csv, https://tie.digitraffic.fi/api/tms/v1/stations, https://www.digitraffic.fi/en/terms-of-service/
- License: CC BY 4.0
- License evidence: https://www.digitraffic.fi/en/terms-of-service/
- License quote: Fintraffic's open data is licensed under the Creative Commons 4.0 By license. (Credit line: "Source: Fintraffic / digitraffic.fi, license CC 4.0 BY"; same evidence used by accepted digitraffic_rata_train_gps_speed_u8.)
- Natural record: One upstream raw result file = one TMS station x one day (lamraw_<tms>_<yy>_<doy>.csv), i.e. the station's complete per-vehicle event stream for that day; emitted as one uint8 sample of valid per-vehicle speeds in file order (typically 30k-100k vehicles).
- Estimated samples: 300
- Estimated primary values: 16,000,000
- Estimated download bytes: 1,000,000,000
- Estimated primary bytes: 16,000,000
- Decode path: curl each pinned station-day CSV (semicolon-separated, no header; ~3.6-4.5 MB on busy stations; size/ETag pinned). The stations API lists tmsNumber values (send gzip and a Digitraffic-User header). Python csv: field 12 = speed (km/h int), field 13 = faulty flag; keep faulty==0, assert 2<=speed<=198, then write uint8 in file order. Optional auxiliary series: lane/direction/vehicle class (u8), vehicle length (0.1 m). Reject files with a wrong field count, a station/year/day mismatch, or zero valid rows.
- Novelty kind: new_source
- Measurement type: traffic_loop_vehicle_speed
- Instrument line: fintraffic_tms_induction_loop_station
- Archive collection: tie.digitraffic.fi
- Novelty evidence: novelty.py --url https://tie.digitraffic.fi/api/tms/v1/history/raw/ --terms lamraw tms digitraffic: no URL match. The only term match is digitraffic_rata_train_gps_speed_u8, which uses a different service (rata.digitraffic.fi train-location dumps, onboard-GPS speed profiles of trains at ~5 s cadence). No local or downstream family holds per-vehicle roadside spot speeds; traffic_counts members are aggregate counts/bytes, not individual-vehicle magnitudes. novelty.py --type traffic_loop_vehicle_speed / --archive tie.digitraffic.fi: 0 members.
- Homogeneity: One quantity (integer km/h), one sensing process (dual induction loops at Fintraffic TMS stations), one file format; restrict to one calendar year (e.g. 2024, raw files exist since Dec 2021) and valid rows only. Station speed limits differ (50-120 km/h), so per-sample distributions shift, but unit, lattice and generation process are identical (no tick-scale mixing). Choose station-days deterministically (e.g. all active stations on a few fixed weekdays across seasons, or the busiest ~300 station-days) and record the rule.
- Risks: Poor extraction ratio (~1 byte kept per ~60 CSV bytes): ~16 MB of primary output from ~1 GB downloaded, though no leaner source of per-vehicle speeds exists. The judge may also see it as 'another Digitraffic speed' next to the accepted rail-GPS family, but the statistics differ: independent per-vehicle draws, not a smooth profile. Some station-days are tiny (rural, outages); apply a minimum-row filter (e.g. >=5,000 valid vehicles). Per-station access returned 403 for one probed id that does not exist (23001), so build the station list from the stations API. Files are regenerated daily for recent dates; pin older 2024 dates.
- Probe evidence: HEAD lamraw_101_24_100.csv: 200, content-length 3,607,981, last-modified 2024-04-12. lamraw_116_24_150.csv: 200, 4,485,217 bytes. A 600-byte range GET showed rows like '101;24;100;0;0;13;740;3.800;2;1;1;79;0;1374;1712620813567;0' (speed field = 79 km/h). The official TMS documentation page gives the field order (... vehicle class; speed (km/h); faulty ...) and the faulty rule 'speed < 2 or speed >= 199', and states 'The data is converted to a CSV format but not altered in any way.' The stations API is live (FeatureCollection, 450+ stations). The terms-of-service page carries the CC 4.0 BY sentence.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_003801_837094.jsonl`).
