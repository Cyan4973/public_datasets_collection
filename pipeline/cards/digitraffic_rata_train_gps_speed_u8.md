# Fintraffic Digitraffic Rail: Onboard-GPS Train Speed Profiles (integer km/h, ~5 s fixes) per Train Run, Finnish Rail Network 2024, UInt8

- Candidate id: `digitraffic_rata_train_gps_speed_u8`
- Width: uint8
- Quantity: Instantaneous train ground speed in km/h (integer, 0-~220) reported by each train's onboard GPS unit roughly every 5 s, ordered by timestamp within one train run (trainNumber + departureDate).
- Source: https://www.digitraffic.fi/en/railway-traffic/
- Resources: https://rata.digitraffic.fi/api/v1/train-locations/dumps/, https://rata.digitraffic.fi/api/v1/train-locations/dumps/?prefix=digitraffic-rata-train-locations-2024-, https://rata.digitraffic.fi/api/v1/train-locations/dumps/digitraffic-rata-train-locations-2024-03-12.zip
- License: CC BY 4.0
- License evidence: https://www.digitraffic.fi/en/terms-of-service/
- License quote: Fintraffic's open data is licensed under the Creative Commons 4.0 By license. It gives the right to distribute, remix, tweak, and build upon our data, even commercially, as long as you credit the source for the original creation.
- Natural record: One complete train run (trainNumber, departureDate): all of the run's GPS location fixes sorted by timestamp, emitting the native integer `speed` field. A run is retained exactly when it has >=1000 fixes and every speed is an integer 0..255 (AEGIS-style completeness rule). No clamping or filling.
- Estimated samples: 15,000
- Estimated primary values: 40,000,000
- Estimated download bytes: 900,000,000
- Estimated primary bytes: 40,000,000
- Decode path: curl the daily S3 dump zips (public bucket rata-train-location-dumps-prd behind rata.digitraffic.fi; ~11-21 MB/day for 2024). Python zipfile streams the single member train-locations-YYYY-MM-DD.json (~230 MB uncompressed) in 4 MB chunks, with a regex/incremental parse of records {trainNumber, departureDate, timestamp, location, speed, accuracy}. Group by (trainNumber, departureDate), sort by timestamp, dedupe identical timestamps, write bytes(speeds). Checked on 2024-03-12: 1,304 runs, 1,212,801 fixes, max speed 193, median run 604 fixes; 262 runs have >=1000 fixes, giving 674 KB of u8.
- Novelty kind: new_quantity
- Measurement type: rail_vehicle_speed_profile
- Instrument line: fintraffic_onboard_train_gps
- Archive collection: rata.digitraffic.fi
- Novelty evidence: novelty.py --url (rata.digitraffic.fi dumps) --terms digitraffic train-locations railway: no URL, recipe, ledger or downstream match. The only term hit is 'railway' on the unrelated MetroPT-3 compressor digital states. Read-only zlsim feature probe on the 262 run samples from 2024-03-12: nearest downstream:seismic_waveform_u8 0.074, local mpc_landsat_c2_l1_mss_dn_u8 0.078, aegis_obd_pid_value_u8 0.083. All are above the 0.05 redundancy threshold, so OK is expected. Rail-vehicle GPS speed profiles (long cruise plateaus, stops to 0 at stations, smooth ramps at 5 s cadence) are absent from the local and downstream corpora.
- Homogeneity: Single quantity and unit (GPS ground speed, integer km/h), single generation process (Fintraffic onboard GPS feed, ~5 s cadence), single network. Long-distance passenger, commuter and freight runs share unit and lattice; the builder may restrict by trainCategory, but the run-length rule already removes short commuter shuttles. Pin a contiguous 2024 date range (e.g., 2024-01-01..2024-02-29); do not mix in the 2017-2019 dumps, whose cadence may differ.
- Risks: Each day's JSON is large (~230 MB uncompressed), so it needs a streaming parse, not json.load of the whole file. Zero-speed share is ~18.6% (stationary at stations), acceptable. Some fixes repeat stale GPS values (same speed and coordinates across consecutive timestamps); that is genuine feed behavior and should be kept. The >=1000-fix rule must be documented as the natural-record completeness rule. Shares the vehicle_telemetry type with AEGIS and OpenF1, but the probe puts it 0.083 from AEGIS, so not redundant.
- Probe evidence: S3 listing https://rata.digitraffic.fi/api/v1/train-locations/dumps/?prefix=digitraffic-rata-train-locations-2024-03 returned 31 daily zips (10.5-21.4 MB). A range GET of the zip tail read the EOCD: one deflate member, train-locations-2024-03-12.json, 233,853,145 bytes uncompressed. The full 13.7 MB day was downloaded to /tmp for the feature probe; parse stats are in decode_path. License page fetched (CC BY 4.0 quote).

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_8bit/scout.20261129_222904_792847.jsonl`).
