# Transport Infrastructure Ireland (TII) Weigh-in-Motion 2014/2015 Per-Vehicle Records, Vehicles over 3,500 kg (data.gov.ie, CC BY 4.0): Per-Axle Static-Equivalent Axle Loads (kg) and Inter-Axle Spacings (mm), Native Integers as UInt16

- Candidate id: `tii_wim2014_hgv_axle_load_spacing_u16`
- Width: uint16
- Quantity: Two primary series. (1) Axle load in kg for each axle of each weighed heavy vehicle, in passage order, axles front to rear (values on a 10 kg grid, mostly multiples of 50-100 kg; 80..22700 in probe). (2) Inter-axle spacing in mm between consecutive axles (multiples of 50 mm; 500..11550 in probe).
- Source: https://data.gov.ie/dataset/wim-data-2014
- Resources: http://data.tii.ie/Datasets/WimSensors/wim-2014-gvw-over-3500.zip, http://data.tii.ie/Datasets/WimSensors/wim-traffic-counters.dat, https://data.gov.ie/api/3/action/package_show?id=wim-data-2014
- License: CC-BY-4.0
- License evidence: https://data.gov.ie/dataset/wim-data-2014
- License quote: data.gov.ie CKAN package 'wim-data-2014' (organisation transport-infrastructure-ireland): license_id 'CC-BY-4.0'. Description: 'This is a once off data set of per vehicle WIM records captured as part of a TII study in 2014/2015 ... one containing vehicles weighing over 3,500kg'.
- Natural record: One WIM station-day: the continuous log of all heavy vehicles weighed by one TII WIM site (site no. in the last column) during one UTC day (from the MATLAB serial date). Records are sorted by timestamp. The sample is that station-day's axle loads (series 1) or axle spacings (series 2) in passage order. About 2,000 HGVs x ~4 axles = ~8,000 values per station-day.
- Estimated samples: 2,000
- Estimated primary values: 28,000,000
- Estimated download bytes: 89,256,952
- Estimated primary bytes: 56,000,000
- Decode path: curl the 89,256,952-byte zip (Accept-Ranges ok). Python zipfile reads 4 deflated members pvr-wim-2014-gvw-over-3500/000N_part_00, each ~153 MB of tab-separated text with 50 fields: datenum, GVW kg, length mm, n_axles, lane, wheelbase mm, headway, gap, then 20 alternating axle-load/axle-spacing fields, class id, site no. For each row n=int(f[3]); v=f[8:8+2n-1]; loads=v[0::2], spacings=v[1::2]. Validate sum(loads)==GVW (held for 27,116/27,116 probe rows). Group by (site, floor(datenum)), sort by datenum, and pack '<H'.
- Novelty kind: new_modality
- Measurement type: vehicle_axle_load
- Instrument line: TII national-road weigh-in-motion (WIM) sensor stations
- Archive collection: data.gov.ie / data.tii.ie WimSensors
- Novelty evidence: novelty.py --url http://data.tii.ie/Datasets/WimSensors/wim-2014-gvw-over-3500.zip --terms weigh-in-motion axle tii: no URL, registry or ledger matches (the only recipe term hit is 'axle' in a Velodyne title). --type vehicle_axle_load --archive data.gov.ie: 0/0. No weigh-in-motion or traffic-load quantity exists in the vocabulary; traffic_counts holds pageview, bytes and parking/ride counts only.
- Homogeneity: Each series has one unit and one measurement process: piezo/quartz WIM sensors at about 6 TII national-road sites, all exported by one TII study. Loads are kg on a 10 kg grid; spacings are mm on a 50 mm grid. Load and spacing are separate series, not interleaved. The >3,500 kg filter is the publisher's own product, so the population is heavy vehicles throughout. Sites differ in calibration but share unit, lattice and process; the builder may also check per-site distributions.
- Risks: Rows are not time-ordered inside a part (Redshift UNLOAD), and a station-day may span all 4 parts, so the builder must read the whole zip before grouping; it is only 89 MB. The data is a one-off 2014/2015 study, with no other years. The 'Headway/Gap' fields read 0 in the probe and are not used. GVW itself is excluded: it exceeds 65535 in rare records (104,200 kg in the all-vehicle file), and dividing by 10 would be a remap. The judge could challenge station-day as a grouping of per-vehicle rows. The case for it: it is a sensor's continuous event log, like per-detector photon event lists. Byte statistics are iid-like draws on a lattice (zlib 1.77x loads, 2.34x spacings). That shape is distinctive (multimodal tandem-spacing peaks) but has not been tested against Strict v2. data.tii.ie is http and redirects to https; it served 200 with content-length.
- Probe evidence: HEAD: wim-2014-gvw-over-3500.zip 200, content-length 89256952, accept-ranges bytes, last-modified 2018-06-05. Zip EOCD/central directory over a range lists 4 deflated members of 153.3-153.7 MB uncompressed. A 600 KB range of member 0 inflated to 27,116 complete rows, all 50 fields, site 1015, 33 distinct days. Axle-load sums equal GVW in 27,116/27,116 rows; 3.97 axles per vehicle. Loads: 107,533 values, min 80, max 22700, 386 distinct, entropy 6.77 bits, zlib 1.77x, top 5900/6200/5600 kg. Spacings: 80,417 values, min 500, max 11550, 187 distinct, entropy 5.47 bits, zlib 2.34x, top 1300 (13,449), 1250 (12,557), 1200 mm. The all-vehicle file (734 MB, same layout) was probed too but not proposed.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_032508_750511.jsonl`).
