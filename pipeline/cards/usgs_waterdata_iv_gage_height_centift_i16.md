# USGS Water Data OGC API 'continuous' Instantaneous Values: Approved 15-Minute River Gage Height (parameter 00065) per Site-Water-Year at Non-Tidal Streamgages, Native 0.01-ft Lattice as Int16

- Candidate id: `usgs_waterdata_iv_gage_height_centift_i16`
- Width: int16
- Quantity: Stage (gage height above the local gage datum) of rivers and streams, recorded every 15 minutes by USGS streamgages (pressure transducers, bubblers, radar or shaft encoders). Published at 0.01 ft and stored as integer hundredths of a foot.
- Source: https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous
- Resources: https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/items?monitoring_location_id=USGS-01646500&parameter_code=00065&time=2023-01-01T00:00:00Z/2024-01-01T00:00:00Z&f=csv&properties=time,value&skipGeometry=true&limit=50000, https://api.waterdata.usgs.gov/ogcapi/v1/collections/time-series-metadata/items?parameter_code=00065&f=json&limit=2&skipGeometry=true
- License: US Government public domain (USGS)
- License evidence: https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits
- License quote: USGS-authored or produced data and information are considered to be in the U.S. Public Domain.
- Natural record: One streamgage's complete water-year (Oct 1 - Sep 30) instantaneous 15-minute gage-height series, ~35k values. Continuous time series, one API request each.
- Estimated samples: 300
- Estimated primary values: 10,000,000
- Estimated download bytes: 360,000,000
- Estimated primary bytes: 20,000,000
- Decode path: Discover sites via time-series-metadata (parameter_code=00065, computation_identifier=Instantaneous, primary, begin <= 2022-10-01) and pin the list. curl one CSV request per site-water-year (properties=time,value, limit=50000, approval_status Approved). Python csv: round(float(value)*100) with an exactness check; reject sites whose values fall outside int16 (elevation-datum gages) and tidal sites; struct.pack('<h').
- Novelty kind: new_content_same_modality
- Measurement type: streamflow_stage
- Instrument line: usgs_streamgage_network_instantaneous
- Archive collection: api.waterdata.usgs.gov/ogcapi/continuous
- Novelty evidence: novelty.py --url finds no match for api.waterdata.usgs.gov. measurement_type streamflow_stage exists only as 64-bit baseline families (usgs_nwis_gage_height_daily, usgs_nwis_streamflow_daily, usgs_daily_values_large) built from legacy waterservices DAILY means. This candidate uses the 15-minute instantaneous-value product (different files, cadence and lattice behaviour) from the new OGC API, at 16 bits where no hydrograph or stage family exists. Labelled honestly as the same modality, new content.
- Homogeneity: One quantity (gage height), one unit and lattice (0.01 ft), one cadence (15 min), Approved data only. Site ranges differ but share the same lattice, which the criteria accept. Do not mix in discharge (00060), which has variable significant figures and orders of magnitude, or tidal or elevation-datum gages.
- Risks: (1) Same quantity as the 64-bit USGS daily gage-height baseline; the judge may treat it as a width or representation variant, although the product (instantaneous vs daily mean) and source files differ. (2) The legacy waterservices.usgs.gov IV endpoint now returns 503; only the new OGC API (v0/v1) works. Without an API key the server may rate-limit (no rate headers seen), so download.sh should pace requests and retry. (3) Highly run-heavy (65% zero deltas), so a fill warning is unlikely but compressibility is high. (4) The extraction ratio is moderate (~34 B CSV per 2-byte value); no leaner bulk source exists.
- Probe evidence: Legacy NWIS IV -> 301 then 503. OGC API v1 continuous/items CSV -> 200. Site 01646500 (Potomac near Washington), calendar 2023: 34,765 rows in one request (1.18 MB). Values 2.32..6.25 ft = 232..625 hundredths, 392 distinct. 65.3% zero deltas, top deltas 0/-1/+1/+2. zlib-9 on the u16 pack is 4.89. time-series-metadata items list Instantaneous 00065 series with begin/end and approval info.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_064430_578327.jsonl`).
