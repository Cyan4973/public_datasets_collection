# City of Austin Wavetronix Radar Traffic Counts (data.austintexas.gov i626-g7ub, Public Domain): Native 8-bit Per-Detector 15-Minute Arterial Vehicle Volume and Lane Occupancy, Stored Time Order, One Detector's Complete 2017-12..2021-09 Series per Sample, UInt8

- Candidate id: `austin_wavetronix_radar_15min_lane_volume_occupancy_u8`
- Width: uint8
- Quantity: Two primary series, each one homogeneous scalar per detector per 15-minute bin. (1) volume: vehicle count per bin from a Wavetronix SmartSensor radar on one approach/direction of an Austin arterial intersection, integer 0-255. 2,464 rows sit exactly at 255, which looks like the sensor's 8-bit bin-counter ceiling and points to native byte storage. (2) occupancy: percent time occupied, integer, about 31% zeros and a long tail. 69 rows are above 100, up to 255, and are kept as stored. Speed (integer mph, max 158) is left out on purpose: it is the same regime as webtris_midas_motorway_15min_avg_speed_mph_u8.
- Source: https://data.austintexas.gov/Transportation-and-Mobility/Radar-Traffic-Counts/i626-g7ub
- Resources: https://data.austintexas.gov/resource/i626-g7ub.csv?$select=detid,year,month,day,hour,minute,volume,occupancy&$order=detid,year,month,day,hour,minute,row_id&$limit=50000&$offset=0, https://data.austintexas.gov/api/views/i626-g7ub.json
- License: Public Domain (City of Austin Open Data)
- License evidence: https://data.austintexas.gov/api/views/i626-g7ub.json
- License quote: "license": {"name": "Public Domain"}; attribution: "City of Austin, Texas - data.austintexas.gov"
- Natural record: One radar detector (detid, i.e. one lane-group/direction at one intersection, 86 detectors), with its complete 15-minute series over the dataset life (2017-12-16..2021-09-09) in time order. Order is year, month, day, hour, minute, with row_id as the tie-break. The curdatetime column is broken (it parses as 1970-01-18), so it must not be used for ordering.
- Estimated samples: 86
- Estimated primary values: 13,668,000
- Estimated download bytes: 250,000,000
- Estimated primary bytes: 13,668,000
- Decode path: curl pages the SODA CSV endpoint with a $select projection and a deterministic $order (detid, year, month, day, hour, minute, row_id), $limit 50000 with $offset. 6,834,237 rows total (SELECT count(*) checked 2026-12-23). Python csv.reader parses the volume and occupancy fields, which come as '26.0'-style floats with integer values. The build asserts integrality and 0<=v<=255, then writes one uint8 file per detector per series. The build should fail on non-integers or values above 255.
- Novelty kind: new_source
- Measurement type: road_traffic_flow_intensity
- Instrument line: wavetronix_smartsensor_arterial_radar_detector_15min
- Archive collection: data.austintexas.gov (City of Austin Socrata open data, Transportation and Mobility)
- Novelty evidence: No recipe, registry entry or candidate uses data.austintexas.gov i626-g7ub or Wavetronix (grep of datasets/*/manifest.toml, attempts/dataset_status.tsv and pipeline/candidates.tsv; austin_bluetooth_itmf_vehicle_travel_time_u16 is a different City of Austin dataset and quantity). Existing related families: road_traffic_flow_intensity has madrid_urb_traffic_detector_15min_intensity_u16 (16-bit) and usdot_dcm_portland_i205_loop_20s_volume_speed_u8 (freeway dual loops, 20 s bins, counts 0-20). traffic_loop_occupancy has only usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16 (16-bit scans), so 15-minute percent occupancy at 8 bits is new for this width. These are arterial (signalised) radar 15-minute bins spanning the full 0-255 counter range, with strong diurnal and weekly cycles, so their statistics differ from 20-second freeway counts.
- Homogeneity: One sensor family (Wavetronix SmartSensor radar), one agency, one bin length (15 minutes), one unit per series (vehicles per bin; percent occupancy). Speed is excluded. Each detector is a natural record; detectors are not concatenated. Volume and occupancy are distinct quantities, not symmetric siblings.
- Risks: Strict v2: volume may resemble other diurnal u8 count series, for example dataverse_ceew_up_smart_meter_3min_energy_wh_u8 or the Portland 20 s volumes (in the pipeline). Occupancy is heavily zero-inflated. Duplicate timebins may exist and are kept as stored. A few detectors have only about 13.6k rows; the median is about 92k. The dataset stopped updating in 2021, so it is stable but historical. The SODA rows.csv bulk export is not used; build from the /resource/ endpoint with paging.
- Probe evidence: 2026-12-23: SODA JSON queries answered: count(*)=6,834,237; GROUP BY detid gives 86 detectors (max 110,931 rows, median 91,996, min 13,608; 82 have at least 20k). Occupancy top values: 0 (2.10M), 1 (746k), 2 (598k) ... . 69 rows have occupancy above 100. 2,464 rows have volume = 255. Column metadata: volume max 255.0, occupancy max 255, speed max 158. A sample of detid=1 rows confirmed the integer-valued fields.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_8bit/scout.20261223_222224_749397.jsonl`).
