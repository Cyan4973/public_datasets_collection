# DWD Climate Data Center Open Data (CC BY 4.0): German Station Hourly Sunshine Duration (SD_SO, integer minutes 0-60) from Electronic SONIe Sunshine Sensors, Electronic-Era Hourly Series per Station (03-20 UTC), UInt8

- Candidate id: `dwd_cdc_hourly_sunshine_duration_u8`
- Width: uint8
- Quantity: Hourly sunshine duration: the minutes within each hour in which direct-beam irradiance exceeded the WMO sunshine threshold (120 W/m2), measured by electronic SONIe sunshine-energy sensors. Integer 0..60.
- Source: https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/sun/
- Resources: https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/sun/historical/, https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/sun/historical/SD_Stundenwerte_Beschreibung_Stationen.txt, https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/sun/historical/stundenwerte_SD_00044_19710101_20251231_hist.zip, https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt
- License: CC-BY-4.0
- License evidence: https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt
- License quote: The Creative Commons BY 4.0 - Licence "CC BY 4.0" apply. For detailed information see https://www.dwd.de/copyright (Status: May 2024)
- Natural record: One station's historical hourly sunshine file (stundenwerte_SD_<id>_..._hist.zip), restricted to the electronic-sensor period. The included Metadaten_Geraete_Stundensumme_Sonnenschein file gives the date ranges with Messverfahren 'Sonnenscheindauer, elektr.' (SONIe). Campbell-Stokes 0.1-h-lattice years are excluded.
- Estimated samples: 289
- Estimated primary values: 35,000,000
- Estimated download bytes: 300,000,000
- Estimated primary bytes: 35,000,000
- Decode path: curl the station zips listed in the historical directory (636 zips, 423 MB total; only stations whose end date is 2020 or later are needed, about 289). Use zipfile to read produkt_sd_stunde_*.txt (semicolon CSV: STATIONS_ID;MESS_DATUM;QN_7;SD_SO;eor) and the device-metadata txt (latin-1). Keep rows whose MESS_DATUM falls inside the 'elektr.' device intervals, drop -999 missing values, check that each value is an integer in 0..60, and write it as uint8 in time order.
- Novelty kind: new_source
- Measurement type: sunshine_duration
- Instrument line: dwd_sonie_electronic_sunshine_sensor
- Archive collection: dwd_cdc_opendata
- Novelty evidence: novelty.py --type sunshine_duration --archive dwd_cdc_opendata gives 0 matches. The only DWD recipe is dwd_radolan_rw_precip_i16 (radar grids, different product). Sunshine exists only as daily totals at 16-bit (baseline noaa_ghcn_daily_tsun_by_station and downstream ghcn_tsun). Hourly sunshine minutes on a 1-minute lattice is a different, bounded, U-shaped process, and no 8-bit sunshine family exists. The existing met_station_obs u8 families (USCRN RH, ASOS wind, ASOS temperature, SNOTEL snow depth) are smooth or noisy, while this is a bimodal 0/60 duty-cycle series.
- Homogeneity: Only the electronic SONIe-era rows go in (1-minute lattice 0..60). The pre-2000s Campbell-Stokes era is excluded because it is on a 6-minute (0.1 h) lattice and is a different regime. In the electronic era every station reports hours 03-20 UTC, so the cadence is uniform. One unit and one sensor family across all stations.
- Risks: The vocabulary type met_station_obs is crowded (22 members), though the statistics differ from the smooth u8 station series. The SONIe vs SONIe e3 sensor revisions should be checked for any lattice change (probe: both give integer minutes). The builder must parse the device-metadata intervals per station. The U-shape is similar to the Movebank wet-count candidate, so the two could clone each other. Zero fill in winter months is about 58% at the probe station, under the 80% warning.
- Probe evidence: The directory listing shows 636 hist zips totalling 422.7 MB. The station list has 289 stations with end date 2020 or later, about 5,322 electronic-era station-years, about 35M values. One zip probed (station 44, 1.08 MB) has device metadata showing Campbell-Stokes up to 2005, then SONIe from 2007-04-01. Electronic-era values: 122,035, 61 distinct (integer minutes 0..60), H0 3.14 bits, top 0 (71,249), 60 (12,619), 1, zlib 2.78x, lzma 2.96x. Hours are 03-20 UTC only. The older era shows the 6-min lattice (6, 12, 18 ...), which confirms the need to filter.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_8bit/scout.20261215_221951_354986.jsonl`).
