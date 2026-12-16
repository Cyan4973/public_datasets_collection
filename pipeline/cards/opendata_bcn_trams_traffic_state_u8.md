# Open Data BCN 'Informació de l'estat del trànsit per trams' (Barcelona Traffic Management Centre, CC BY 4.0): Per-Section Road-Traffic Congestion State Codes (estatActual 0-6: 0 no data, 1 very fluid, 2 fluid, 3 dense, 4 very dense, 5 congested, 6 closed) at ~10-15-min Snapshot Cadence, One Section-Month Timeline per Sample, Calendar 2025, UInt8

- Candidate id: `opendata_bcn_trams_traffic_state_u8`
- Width: uint8
- Quantity: Ordinal road-traffic congestion level of one Barcelona street section (tram) as published by the city traffic management centre in each snapshot (estatActual column); native small-integer code 0-6 with ordering meaning (1..5 increasing congestion, 6 road cut, 0 = no data).
- Source: https://opendata-ajuntament.barcelona.cat/data/en/dataset/trams
- Resources: https://opendata-ajuntament.barcelona.cat/data/api/3/action/package_show?id=trams, https://opendata-ajuntament.barcelona.cat/data/dataset/8319c2b1-4c21-4962-9acd-6db4c5ff1148/resource/8fefbe51-8184-4555-8378-3708c8d25200/download, https://opendata-ajuntament.barcelona.cat/data/dataset/8319c2b1-4c21-4962-9acd-6db4c5ff1148/resource/fb9bda08-d820-4dcc-864d-41827d9a9f9e/download, https://opendata-ajuntament.barcelona.cat/data/api/3/action/package_show?id=transit-relacio-trams
- License: CC-BY-4.0
- License evidence: https://opendata-ajuntament.barcelona.cat/data/api/3/action/package_show?id=trams
- License quote: trams | Traffic state information by sections of the city of Barcelona | license_title: Creative Commons Attribution 4.0
- Natural record: One street section's (idTram) estatActual timeline over one published calendar-month CSV file (YYYY_MM_<Mes>_TRAMS_TRAMS.csv), in snapshot-time order; ~4,000 snapshots per section-month.
- Estimated samples: 6,384
- Estimated primary values: 24,000,000
- Estimated download bytes: 535,209,084
- Estimated primary bytes: 24,000,000
- Decode path: curl the 12 monthly 2025 CSVs (CKAN resource download URLs listed by package_show, sizes pinned: 35-52 MB each, 535,209,084 B total). Python csv module: header 'idTram,data,estatActual,estatPrevist'; group rows by idTram, sort by 'data' (YYYYMMDDhhmmss), emit estatActual as uint8 per section-month; validate every code in 0..6 and timestamps monotonic within a section. estatPrevist (15-min forecast state) is a near-duplicate sibling and should NOT be emitted as a second primary series (optionally auxiliary only).
- Novelty kind: new_quantity
- Measurement type: road_traffic_congestion_state
- Instrument line: bcn_traffic_management_centre_section_state
- Archive collection: opendata_bcn
- Novelty evidence: novelty.py --terms trams 'estat del transit' 'traffic state' -> no matches in recipes, registry, ledger, downstream or downstream_registry; novelty.py --type road_traffic_congestion_state --archive opendata_bcn -> same_measurement_type (0), same_archive_collection (0). No traffic-congestion-state family exists at any width (vocabulary has traffic_counts, vehicle_telemetry, shared_mobility_dock_availability but no congestion level codes). Same portal as accepted opendata_bcn_bicing_station_bikes_available_u8 (STRONG) but a different dataset/material (road-section traffic state from the city traffic management centre, not GBFS dock counts); the TRAMS files are not used by any recipe (grep of manifests for opendata-ajuntament only finds the Bicing dataset).
- Homogeneity: One quantity (estatActual), one code book, one publisher process, one city network, one calendar year (2025) of monthly files with identical schema. One series only; the forecast column estatPrevist is excluded to avoid a sibling clone. ~532 sections per snapshot.
- Risks: (1) Fill: in a 1.5 MB mid-January-2026 probe chunk, code 0 (no data) was 48% of values overall and 181 of 532 sections had >80% zeros -> fill warnings; builder should document a policy (e.g. emit only section-months with a minimum share of valid 1-6 codes, keeping 0 natively inside retained timelines) rather than silently filtering. (2) Strict v2 proximity to other low-cardinality ordinal timelines (dwd okta cloud cover, Bicing counts) is possible though the diurnal congestion dynamics and code distribution differ. (3) Snapshot cadence is irregular (~10-15 min) and may have gaps; timelines must not be resampled. (4) Extraction ratio ~4.5% (CSV text vs u8 kept) but absolute kept signal ~24 MB, no leaner source.
- Probe evidence: package_show?id=trams returned 111 resources (monthly CSVs 2017-10..2026) with license_title 'Creative Commons Attribution 4.0'. Range GETs with -L on 2026_01 CSV returned 206 with header 'idTram,data,estatActual,estatPrevist' and rows like '11,20260101001143,1,2'. Mid-file 1.5 MB range (bytes 25,000,000-26,500,000) parsed: value counts {0:31618, 2:16716, 1:14097, 3:2196, 4:523, 6:370, 5:275}, 532 distinct sections, 125 snapshots (timestamps 05:20:52, 05:35:55, 05:45:53 ...). 2025 resource sizes from CKAN metadata total 535,209,084 bytes.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_122451_141606.jsonl`).
