# Irish National Tide Gauge Network (Marine Institute Ireland, CC BY 4.0): 5-Minute Coastal Sea Level above Lowest Astronomical Tide per Station-Year, Native Millimetre Lattice as Int16

- Candidate id: `marine_ie_intgn_tide_gauge_water_level_mm_i16`
- Width: int16
- Quantity: Observed water level relative to Lowest Astronomical Tide (Water_Level_LAT) at Irish coastal and harbour tide gauges, 5-minute sampling, published at 0.001 m resolution and stored as integer millimetres (exact: every probed value is an integer mm). Typical range ~0..6000 mm. Small negative values are possible during negative surges, hence signed int16.
- Source: https://erddap.marine.ie/erddap/tabledap/IrishNationalTideGaugeNetwork.html
- Resources: https://erddap.marine.ie/erddap/tabledap/IrishNationalTideGaugeNetwork.csv?time%2CWater_Level_LAT%2CQC_Flag&station_id=%22Galway%20Port%22&time%3E=2023-01-01T00%3A00%3A00Z&time%3C2024-01-01T00%3A00%3A00Z, https://erddap.marine.ie/erddap/info/IrishNationalTideGaugeNetwork/index.csv
- License: CC-BY-4.0
- License evidence: https://erddap.marine.ie/erddap/info/IrishNationalTideGaugeNetwork/index.csv
- License quote: attribute,NC_GLOBAL,license,String,Creative Commons Attribution 4.0 (https://creativecommons.org/licenses/by/4.0/)
- Natural record: One station's complete calendar-year 5-minute water-level series (one ERDDAP query per station_id and year), ~105k values. It is a continuous time series, not a concatenation of independent records.
- Estimated samples: 200
- Estimated primary values: 19,000,000
- Estimated download bytes: 300,000,000
- Estimated primary bytes: 38,000,000
- Decode path: curl one ERDDAP tabledap request per station-year: .csv with time,Water_Level_LAT,QC_Flag (~2.8 MB each), or .nc (NetCDF-3 classic, pure-stdlib parse, ~1.3 MB each) to halve transfer. Python: parse rows, drop NaN (fill -9999) or gap-mark them, round(float*1000) with an exactness check (abs residual < 1e-6), range-check within int16, struct.pack('<h'). The station list comes from &distinct() queries per year.
- Novelty kind: new_source
- Measurement type: water_level
- Instrument line: irish_national_tide_gauge_network
- Archive collection: erddap.marine.ie
- Novelty evidence: novelty.py --url on the ERDDAP dataset finds no URL matches and no registry or pipeline entries for erddap.marine.ie. The measurement_type water_level exists only at 64 bits (noaa_coops_water_level, noaa_tides_water_level, noaa_stofs2d model), and there is no 16-bit tide-gauge or sea-level family. This is a different agency and network, on a native integer-mm lattice rather than f64 metres.
- Homogeneity: Single quantity (water level re LAT), single unit and lattice (1 mm), single cadence (5 min), one network and processing chain. Exclude duplicate secondary sensors at the same site ('Howth Water Level 2', 'Union Hall Harbor 2'), which are redundant siblings. Exclude the separate river-gauge dataset. Optionally require QC_Flag==1 or keep QC as an auxiliary.
- Risks: (1) Smooth tidal series: zlib only 1.16 on raw values, but delta-coded it is highly compressible. Strict v2 clone risk against other smooth 16-bit series is moderate and unknown. (2) Download is ERDDAP query-driven: pin station list, years and row counts, and verify sizes since there are no static files. (3) Station count grows from ~10 (2015) to ~23 (2024), with partial years at commissioning; set a minimum completeness threshold. (4) Attribution is required (CC BY).
- Probe evidence: The ERDDAP info page lists license CC BY 4.0, time_coverage_start 2000-07-26, resolution PT5M, Water_Level_LAT float with _FillValue -9999. A 20-minute all-station query listed 14+ live stations. A Galway Port January 2023 query returned 8,869 rows (of 8,928 expected); QC_Flag 1 for 8,868. Values span 92..5437 mm with 3,756 distinct values, all exact integer mm. 5-min deltas range -1029..155 mm. zlib-9 on the u16 pack is 1.16. A distinct station_id query gave 10 stations in June 2015 and 23 in June 2024.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_064430_578327.jsonl`).
