# UK Power Networks Low Carbon London Smart-Meter Trial (London Datastore, CC BY 4.0): Half-Hourly Household Electricity Consumption of 5,567 London Households (Nov 2011-Feb 2014), Native 0.001 kWh Lattice as Integer Wh, UInt16, One Household per Sample

- Candidate id: `london_lcl_smart_meter_halfhourly_wh_u16`
- Width: uint16
- Quantity: Energy consumed by one household in each 30-min interval (kWh/hh, 3-decimal meter resolution), stored as integer Wh (0-~5,800). This is a dense, heavy-tailed, low-magnitude count-like series with daily cycles and spikes.
- Source: https://data.london.gov.uk/dataset/smartmeter-energy-use-data-in-london-households
- Resources: https://data.london.gov.uk/download/vqm0d/04feba67-f1a3-4563-98d0-f3071e3d56d1/Partitioned%20LCL%20Data.zip
- License: CC BY 4.0
- License evidence: https://data.london.gov.uk/dataset/smartmeter-energy-use-data-in-london-households
- License quote: Licence: Creative Commons Attribution (CC BY 4.0) https://creativecommons.org/licenses/by/4.0/
- Natural record: One household (LCLid) full half-hourly consumption series in DateTime order. Median length is about 25-31k values, and some households run across adjacent partition files. 'Null' readings are skipped and counted.
- Estimated samples: 5,560
- Estimated primary values: 167,000,000
- Estimated download bytes: 795,722,689
- Estimated primary bytes: 334,000,000
- Decode path: curl the 168-file partitioned ZIP (deflate, 795,722,689 B; the server ignores Range, so download it whole with -C - retry semantics). Python zipfile streams each CSV 'LCLid,stdorToU,DateTime,KWH/hh (per half hour)'. Parse the value with decimal arithmetic (string split, not float) to integer Wh, require that it is an exact multiple of 0.001 kWh and ≤65535, group by LCLid across files, sort by DateTime, then array('H').
- Novelty kind: new_source
- Measurement type: energy_load_series
- Instrument line: Low Carbon London trial smart electricity meters (half-hourly register reads)
- Archive collection: london_datastore_ukpn_lcl
- Novelty evidence: There are no term matches for 'low carbon london', 'smart meter' or 'london' in recipes, registry, ledger or downstream (the 'lcl' hits are LCLS X-ray families). energy_load_series already has household_power_uci (minute kW, 8/64-bit), ukdale IAM appliance power u16 (6-s W) and electricity_load_diagrams (15-min kW, 32-bit). No half-hourly whole-house smart-meter billing data at 16 bits exists in the corpus.
- Homogeneity: One quantity (kWh per half-hour), one meter type and one 0.001 kWh lattice for all households. The Std and dToU tariff groups share the same process, but the builder may keep only Std (~4,443 households) for a cleaner single regime.
- Risks: 1) Strict v2 risk: it shares measurement_type energy_load_series with downstream power_global_active (UCI household minute kW, 0.001 lattice). The statistics differ (30-min energy sums, no long standby runs), but a collision is possible. 2) About 0.4% of values are written with 7 decimals ('0.0450000'-style). The builder must confirm they are still on the 0.001 lattice. 3) Households span partition files and need merging, which is cheap. 4) Fully pseudonymised (MAC ids); no personal data beyond consumption.
- Probe evidence: PROBE OVERRUN (disclosed): the London Datastore ignores Range, so a range GET with -L pulled the full 795,722,689 B ZIP (HTTP 200, liveness confirmed). The file was deleted after the quick stats below. It holds 168 CSV members (e.g. 'Small LCL Data/LCL-June2015v2_0.csv', 50.8 MB). From one member (~1M rows): decimals 3:887,658, 2:89,961, 0:10,388, 1:7,774, 7:4,186; max 5,776 Wh; mode 0 at about 1% then 40-49 Wh; zlib 1.63x on u16; households of 11.7k-30.9k readings.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_100120_803651.jsonl`).
