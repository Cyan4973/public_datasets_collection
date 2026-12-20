# HiSPARC Cosmic-Ray Air-Shower Detector Network (Nikhef, CC BY-SA 4.0) Event Summary Data: GPS-Synchronized Per-Event Shower Trigger Timestamps (ext_timestamp, ns since Unix epoch), One Station-Day per Sample, Native UInt64

- Candidate id: `hisparc_station_shower_trigger_ext_timestamp_ns_u64`
- Width: uint64
- Quantity: GPS-disciplined trigger time of each cosmic-ray extensive-air-shower event at one HiSPARC scintillator station: ext_timestamp = timestamp*1e9 + nanoseconds, nanoseconds since 1970 (about 1.709e18). HiSPARC stores ext_timestamp natively as uint64; the API TSV splits it into its two exact integer parts. Arrivals are a Poisson-like process at about 0.6 Hz with full-ns low digits. A station-504 day had 52,006 events, all gaps positive, a minimum gap of 47.6 µs, a median of 1.15 s and a maximum of 18.2 s.
- Source: https://data.hisparc.nl/
- Resources: https://data.hisparc.nl/data/504/events/?start=2024-03-02+00:00:00&end=2024-03-03+00:00:00&download=True, https://data.hisparc.nl/api/stations/data/2024/3/1/, https://data.hisparc.nl/api/station/504/num_events/2024/3/1/12/, https://data.hisparc.nl/api/
- License: CC-BY-SA-4.0
- License evidence: https://data.hisparc.nl/data/504/events/?start=2024-03-01+12:00:00&end=2024-03-01+12:10:00&download=True
- License quote: # HiSPARC data is licensed under Creative Commons Attribution-ShareAlike 4.0.
- Natural record: One station-day of Event Summary Data (the API events TSV for start=D 00:00:00, end=D+1 00:00:00). Keep ext_timestamp = int(timestamp)*10**9 + int(nanoseconds) for every event, in file order, as one uint64 series (about 50k values).
- Estimated samples: 120
- Estimated primary values: 6,200,000
- Estimated download bytes: 760,000,000
- Estimated primary bytes: 50,000,000
- Decode path: curl the public anonymous events TSV per station-day; a full day returns about 6.3 MB in about 3 s. Python: skip '#' header lines, split on tabs, compute int(col2)*10**9 + int(col3), and pack with struct '<Q'. The license line is in each file's header; download.sh should check it. Suggested selection: about 6 fixed four-detector stations (e.g. 504 SURFsara, plus others from /api/stations/data/) x 20 days each in one season. Check that each day's timestamps are strictly increasing and that the event count is close to /api/station/<n>/num_events/.
- Novelty kind: new_modality
- Measurement type: cosmic_ray_shower_trigger_timestamps
- Instrument line: hisparc_scintillator_station_gps_trigger
- Archive collection: data.hisparc.nl/esd
- Novelty evidence: novelty.py --url https://data.hisparc.nl/... --terms hisparc 'extensive air shower': no URL, recipe, registry, ledger or downstream matches. novelty.py --type cosmic_ray_shower_trigger_timestamps and --archive data.hisparc.nl both return 0. The local cosmic-ray families are 16-bit pulse heights and histograms (LRO CRaTER, MSL RAD), not ground-array GPS event timing.
- Homogeneity: One quantity (GPS trigger time in ns), one clock (GPS), one detector design and one trigger logic. Restrict to four-detector stations so trigger rates, and hence gap scales, stay within one regime (two-detector stations trigger at a different rate). Pulse heights, integrals, particle-count estimates and reconstructed angles are excluded: other widths, proxies or derived values.
- Risks: (1) Timestamp cluster, as for any monotone u64 stream: the usalex smFRET photon timestamps were rejected as a clone of downstream crossref_indexed_ts_u64. Gaps here are about 1e9 ns with random full-ns low bits (30+ bits of entropy per gap), unlike ms or µs bursty web timestamps, and closer in kind to the accepted NIST Bell timetags, so it could land near that family. (2) Weak extraction ratio: about 8 of every 120 bytes of TSV are kept, for about 50 MB absolute. Acceptable but not lean, and there's no projected endpoint. (3) CC BY-SA share-alike obligations. (4) Server-side generation could be slow for busy stations; space the requests out.
- Probe evidence: The /api/ endpoint returned its JSON index. /api/stations/data/2024/3/1/ listed 22 stations with data. num_events for station 504, 2024-03-01 12h: 2,114. The 10-minute TSV for station 504 returned 329 events plus a header containing the CC BY-SA 4.0 line and column definitions (timestamp [UNIX], nanoseconds). The full-day TSV for 2024-03-02 was 6,274,372 bytes in 3.0 s with 52,006 rows. Derived ext_timestamp ran 1709337600397598922 to 1709423996431537788 with 0 non-positive gaps and last digits uniform over 0-9.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_64bit/scout.20261220_031103_357307.jsonl`).
