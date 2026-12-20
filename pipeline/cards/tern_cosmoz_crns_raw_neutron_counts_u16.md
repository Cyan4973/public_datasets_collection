# TERN/CSIRO CosmOz Australian Cosmic-Ray Soil-Moisture Network (CC BY 4.0): Level-0 Raw Hourly Moderated-Neutron Tube Counts (CRS-1000B/2000B detectors), One Station Period-of-Record per Sample, 2010-2026, Native Integer Counts as UInt16

- Candidate id: `tern_cosmoz_crns_raw_neutron_counts_u16`
- Width: uint16
- Quantity: The raw count of epithermal (moderated) cosmic-ray neutrons per logging interval (~1 h) from the CosmOz cosmic-ray neutron sensor (CRNS) at each station. This is processing level 0, the 'count' field, before the pressure, humidity and incoming-intensity corrections.
- Source: https://portal.tern.org.au/metadata/TERN/3567cff4-4a73-439e-a1b4-d30caf3c8959
- Resources: https://landscapes-cosmoz-api.tern.org.au/rest/stations?count=100, https://landscapes-cosmoz-api.tern.org.au/rest/stations/8/observations?processing_level=0&startdate=2016-01-01T00:00:00Z&enddate=2017-01-01T00:00:00Z&count=10000, https://portal.tern.org.au/metadata/TERN/3567cff4-4a73-439e-a1b4-d30caf3c8959
- License: CC BY 4.0
- License evidence: https://portal.tern.org.au/metadata/TERN/3567cff4-4a73-439e-a1b4-d30caf3c8959
- License quote: TERN Data Discovery Portal record 'CosmOz - The Australian Cosmic-ray Soil Moisture Sensor Network': License: Creative Commons Attribution 4.0 International (CC BY 4.0), https://creativecommons.org/licenses/by/4.0/. The record lists the REST API https://landscapes-cosmoz-api.tern.org.au/rest/ as the access method, with levels from 'Raw Data ... straight from the station' up to Level 4.
- Natural record: One CosmOz station: its complete Level-0 hourly neutron-count record from installation to decommissioning or the present
- Estimated samples: 32
- Estimated primary values: 1,900,000
- Estimated download bytes: 75,000,000
- Estimated primary bytes: 3,900,000
- Decode path: curl with --compressed (the API returns Content-Encoding gzip) on /rest/stations/<site_no>/observations?processing_level=0&startdate=<Y>-01-01T00:00:00Z&enddate=<Y+1>-01-01T00:00:00Z&count=20000, one request per station-year, pinned by station list and year. Parse JSON with the json module and take observations[].count in time order. Drop the missing sentinel (-2147483648), non-positive values, values > 65535 and duplicate timestamps. Concatenate one station's years in time order, since the station record is the natural series. Emit uint16 LE.
- Novelty kind: new_quantity
- Measurement type: cosmic_ray_neutron_count_rate
- Instrument line: cosmoz_crs1000b_crs2000b_neutron_detector
- Archive collection: landscapes-cosmoz-api.tern.org.au
- Novelty evidence: novelty.py --url landscapes-cosmoz-api.tern.org.au: no URL matches. --terms cosmoz/crns/tereno: none. 'neutron' matches only neutron-scattering and lab families (DCS TOF, BT1 detector, IMAT, MSL RAD). The soil_moisture_insitu type has only ukceh_cosmos_uk_tdt_soil_vwc_30min_i16, which is buried TDT probe VWC, not neutron counts. No cosmic-ray neutron count-rate family exists at any width; a new measurement_type.
- Homogeneity: One quantity (raw moderated-neutron counts per ~hourly interval), one integer lattice and one network/logger family (Campbell CR1000B/CR2000B tube loggers). Mean count rates differ by site (sensor N0 of ~800-2,700 counts/h), but the unit and generation process are the same. Corrected and derived soil-moisture levels and the pressure/humidity channels are excluded.
- Risks: Small total volume (~2M values, ~4 MB), though the sample sizes are large (median ~60k values). Strict v2 collision risk with other hourly Poisson count-rate families, e.g. the EPA RadNet gamma CPM (radnet_gamma_r02/r05_cpm_u16 downstream): both are integer count rates near 10^3 with sqrt(N) noise, although CRNS dynamics (soil-moisture dips after rain, Forbush decreases, barometric modulation) differ. Some decommissioned stations end with zero counts and a few have isolated spikes (station 8 max 53,160) or sentinels, which need a documented filter. Logging timestamps are irregular (~hourly, :09/:34/:45 offsets).
- Probe evidence: /rest/stations?count=100 lists 34 stations (site 1 Baldry 2011 to site 36 MyallValeB 2025; 2 lack an installation date), about 224 station-years in total, so ~1.96M hourly values. Station 8 (Tullochgorum), 2016, processing_level=0: 8,781 observations, 298,833 B gzipped, counts min 894, median ~1,299, max 53,160. Station 27 (Boorowa) 2024: 8,727 observations, 1,702-2,620, 100% above 255, so the high byte is used. Station 24 2024: 1,982 observations with a -2147483648 sentinel. Station 2 2015-01-01: counts 536, 608, 538. processing_level=1 returned empty for station 2, so level 0 is the raw tier.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_070729_629675.jsonl`).
