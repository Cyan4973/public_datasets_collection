# NOAA NHC ATCF Public Archive (ftp.nhc.noaa.gov/atcf/archive, NWS public domain): Tropical-Cyclone Forecast-Aid ('a-deck') Maximum Sustained Wind VMAX in Integer Knots for Every Model/Aid Forecast Line (dynamical models HWRF/HMON/HAFS/GFS, statistical-dynamical SHIPS/LGEM, consensus IVCN/HCCA, trajectory/CLIPER aids, CARQ/OFCL), Stored DTG x Aid x Tau Order with the Wind-Radii Repeat Rows Dropped, One Storm's Complete a-deck per Sample, Atlantic + Eastern Pacific Storms 2005-2025, UInt8

- Candidate id: `nhc_atcf_adeck_tc_forecast_aid_vmax_knots_u8`
- Width: uint8
- Quantity: Forecast maximum sustained 1-minute surface wind (VMAX, column 9 of the ATCF a-deck record) in integer knots, 0..~185 (0 = the aid gives no intensity, i.e. track-only aids, kept as stored), one value per unique (YYYYMMDDHH, TECH, TAU) forecast point
- Source: https://ftp.nhc.noaa.gov/atcf/archive/
- Resources: https://ftp.nhc.noaa.gov/atcf/archive/2020/aal282020.dat.gz, https://ftp.nhc.noaa.gov/atcf/archive/2024/aal022024.dat.gz, https://ftp.nhc.noaa.gov/atcf/archive/2015/, https://ftp.nhc.noaa.gov/atcf/archive/2025/
- License: U.S. Government public domain (NOAA National Weather Service / National Hurricane Center)
- License evidence: https://www.weather.gov/disclaimer
- License quote: The information on National Weather Service (NWS) Web pages are in the public domain, unless specifically noted otherwise, and may be used without charge for any lawful purpose ... (NHC disclaimer: 'The information on National Weather Service Web servers and Web sites is in the public domain, unless specifically annotated otherwise, and may be used freely by the public.')
- Natural record: One storm's complete a-deck file a{al|ep}NNYYYY.dat.gz. It holds every aid's forecast for that storm in stored order: by DTG, then technique, then forecast hour TAU. Each aid block is a short intensity trajectory (tau 0..120/168 h).
- Estimated samples: 750
- Estimated primary values: 8,000,000
- Estimated download bytes: 520,000,000
- Estimated primary bytes: 8,000,000
- Decode path: curl the per-year directory listing to get the a*.dat.gz names, then curl each file. Python: gzip.decompress, split lines, split on ',', strip fields; VMAX = int(field[8]), TECH = field[4], TAU = field[5], DTG = field[2]. Keep the first line of each (DTG, TECH, TAU) key: later lines are RAD 50/64 wind-radii repeats with the same VMAX. Write uint8 and fail the build on any value outside 0..255. Pure stdlib.
- Novelty kind: new_source
- Measurement type: tropical_cyclone_forecast_intensity
- Instrument line: NHC ATCF forecast-aid guidance (multi-model)
- Archive collection: noaa_nhc_atcf_archive
- Novelty evidence: No ATCF/a-deck/NHC-forecast recipe exists in datasets/, staging/, attempts/dataset_status.tsv or pipeline/candidates.tsv (grep atcf|adeck|tropical returns nothing relevant). The only NHC recipe is nhc_slosh_mom_storm_surge_inundation_feet_u8, a different product (SLOSH raster). No tropical-cyclone forecast intensity measurement type is in novelty.py --vocabulary. Probed aal282020 (Hurricane Zeta): 77,698 lines, 66,883 unique forecast points, 285 aids, VMAX 0..182 with 115 distinct values. Within each aid block the trajectory is smooth (20,20,20,25,20,19,18,...), then it jumps at the next aid, and about 11% of points are 0 runs from track-only aids. That is a multi-regime, piecewise-smooth integer process, not a near-iid code stream.
- Homogeneity: One quantity (forecast VMAX), one unit (integer knots), one archive format (ATCF a-deck) for every sample. Keep AL and EP basins only. One storm file = one sample. The aid set grows over 2005-2025, but the unit and lattice do not change. Recommend excluding aid codes from non-US centres (EC*, EE*, EM*, EG*, UK*, CM* and similar) for rights hygiene. Use one documented prefix list applied to every storm.
- Risks: (1) Rights: the public a-decks include aids derived from ECMWF, UKMO and CMC models (EMX, EE01-50, EGRR, UKX, CMC seen in aal282020). NWS public-domain status covers NHC's files, but the builder should drop those TECH prefixes to be safe. (2) Extraction ratio is about 60:1 (text with ~20+ columns, about 8 MB kept from about 0.5 GB), but no leaner source exists. (3) Strict v2 might find a near neighbour among smooth integer speed series (digitraffic train speed u8, webtris average speed u8). The block-jump structure and 0-runs make that less likely, but it is unverified. (4) Early years have smaller files with fewer aids; the median per-storm count is still well above 1,000.
- Probe evidence: https://ftp.nhc.noaa.gov/atcf/archive/2024/aal022024.dat.gz answered a 1-byte range GET with HTTP 206. Directory listings exist for every year 1850-2025; AL+EP file counts and gz totals: 2005 50 files/8 MB, 2010 34/12 MB, 2015 43/25 MB, 2019 41/25 MB, 2022 36/42 MB, 2024 34/42 MB, 2025 33/46 MB. I downloaded and parsed one 1.05 MB storm file (aal282020) to check the column layout, the VMAX range (0-182), the duplicate wind-radii rows and the aid list.

Proposed by the autocollect scout on 2026-12-24 (transcript `.data/pipeline/logs/scout_8bit/scout.20261224_225249_520220.jsonl`).
