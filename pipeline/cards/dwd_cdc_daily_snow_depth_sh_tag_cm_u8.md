# DWD Climate Data Center German Station Daily Observations, more_precip (tageswerte_RR, CC BY 4.0): Total Snow Depth SH_TAG (observer-measured, native integer cm; -999 missing -> 255), One Complete Station Record (>=30-year span, station elevation <=600 m) per Sample, UInt8

- Candidate id: `dwd_cdc_daily_snow_depth_sh_tag_cm_u8`
- Width: uint8
- Quantity: Daily total snow depth on the ground in integer centimetres, measured by observers at DWD climate and precipitation stations (column SH_TAG). Long summer runs of 0, winter runs of slowly varying cm values, and integer heaping at 5/10 cm at some stations.
- Source: https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/daily/more_precip/historical/
- Resources: https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/daily/more_precip/historical/, https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/daily/more_precip/historical/RR_Tageswerte_Beschreibung_Stationen.txt, https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt
- License: CC-BY-4.0
- License evidence: https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt
- License quote: The Creative Commons BY 4.0 - Licence "CC BY 4.0" apply. For detailed information see https://www.dwd.de/copyright (Status: May 2024).
- Natural record: One station's complete daily record (one tageswerte_RR_<id>_<from>_<to>_hist.zip, file produkt_nieder_tag_*.txt), column SH_TAG in date order. Typical records run 10k-54k days.
- Estimated samples: 2,500
- Estimated primary values: 50,000,000
- Estimated download bytes: 320,000,000
- Estimated primary bytes: 50,000,000
- Decode path: curl the station zips (stdlib zipfile). Parse the semicolon-separated produkt file (latin-1) and take int(SH_TAG). Map -999 to 255 so the daily cadence is kept, or drop it; either way document the choice, and verify.sh must re-check the same policy. Select stations from RR_Tageswerte_Beschreibung_Stationen.txt with Stationshoehe <=600 m and a von-bis span >=30 years. Drop any station whose valid maximum exceeds 254, or that has fewer than about 3,650 valid SH values, and log the counts. Write each station as one uint8 sample.
- Novelty kind: new_source
- Measurement type: station_snow_depth
- Instrument line: DWD climate/precipitation station observers, manual snow-depth stake reading (daily climate term)
- Archive collection: dwd_cdc_observations_germany_climate_daily_more_precip
- Novelty evidence: novelty.py --terms more_precip water_equiv SH_TAG 'fresh snow': no matches. 'snow depth' matches only nrcs_snotel_hourly_snow_depth_u8 (US SNOTEL ultrasonic sensor, hourly, inches) and downstream ghcn_snwd (16-bit). No DWD daily more_precip recipe exists. The accepted DWD CDC recipes use other products (hourly ww, cloud genus, cloud cover, subdaily state of ground, fire index, soil moisture, frost-depth grids). Feature probe distance to SNOTEL snow depth is 0.615, so it is not a byte-level mirror.
- Homogeneity: One quantity (observer snow depth, integer cm), one network and protocol (DWD daily climate and precipitation stations), one file layout. The elevation cap of 600 m and the u8 range check keep alpine stations (Zugspitze reaches 780 cm, Feldberg 350 cm) out, so all samples share one value regime. The other columns (RS precip, RSF form code, NSH_TAG fresh snow) are not mixed in. NSH_TAG could be a second series: its probe distance to SH_TAG is 0.24, above the 0.15 fdist threshold, but keeping one series is cleaner.
- Risks: (1) The -999 missing share is large in some older records (about 26% for station 00003). With the 255 sentinel this is fine but visible; dropping missing values changes the sample semantics. (2) Zero dominance: summer zeros reach 75-90% of values at lowland stations (genuine measurements). (3) Selecting by an elevation cap plus a max<=254 check must be stated explicitly in the README as the u8 scope. (4) Extraction ratio: the zips carry 7 columns and only one is kept (about 320 MB download for about 50 MB output). Each zip is small and it is the leanest official source. (5) DWD revises the historical/ zips about once a year, so pin the file list and checksums.
- Probe evidence: The listing shows 6,156 tageswerte_RR_*_hist.zip files (476 MB total), 4,573 of them with a >=30-year span. The top 2,500 by size total 317 MB. The station description file is live (columns Stations_id, von_datum, bis_datum, Stationshoehe, ...). Five station zips (00003, 01346, 02290, 03987, 05792; 170-290 kB each) were fetched and parsed: header STATIONS_ID;MESS_DATUM;QN_6;RS;RSF;SH_TAG;NSH_TAG;eor. SH_TAG for 00003 Aachen (1891-2011): 38,350 rows, 28,261 valid, max 43 cm. 03987: 48,577 rows, max 70. 02290: 53,691 rows, max 145. 01346 (350 cm) and 05792 (Zugspitze, 780 cm) exceed u8, which is why the elevation cap is needed. Strict v2 feature probe on the 3 lowland stations (valid values only): nearest fdist 0.247 (meped_tel0_p3_codes_u8), then 0.25 (power_kitchen). Distance to SNOTEL snow depth is 0.615 and to DWD frost depth 1.10.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_8bit/scout.20261221_031723_555629.jsonl`).
