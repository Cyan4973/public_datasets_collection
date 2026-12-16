# DWD Climate Data Center Open Data (CC BY 4.0): German Station Hourly Present-Weather Codes from Human Synoptic Observers (WMO 4677 ww 00-99, manual-observation era), One Sample per Station Record, UInt8

- Candidate id: `dwd_cdc_hourly_present_weather_ww_code_u8`
- Width: uint8
- Quantity: Hourly WMO code-table-4677 present-weather code (ww 00-99) reported by station observers. The code is ordinal by decade: 0-19 no precipitation at the station, 20-29 recent phenomena, 30-39 dust/blowing snow, 40-49 fog, 50-59 drizzle, 60-69 rain, 70-79 solid precipitation, 80-99 showers and thunderstorms. Missing (-1) values and automatic wawa codes (100-199) are excluded.
- Source: https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/weather_phenomena/
- Resources: https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/weather_phenomena/historical/, https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/weather_phenomena/historical/stundenwerte_WW_00003_19500401_20110401_hist.zip, https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/weather_phenomena/DESCRIPTION_obsgermany_climate_hourly_weather_phenomena_en.pdf
- License: CC BY 4.0 (DWD CDC terms of use), the same evidence as the accepted dwd_cdc_hourly_sunshine_duration_u8
- License evidence: https://opendata.dwd.de/climate_environment/CDC/Terms_of_use.txt
- License quote: Creative Commons Attribution 4.0 International (CC BY 4.0), as cited in the accepted DWD CDC recipes' manifests for the same Terms_of_use.txt
- Natural record: One station's historical zip (stundenwerte_WW_<id>_<start>_<end>_hist.zip) holding produkt_ww_stunde_*.txt (semicolon CSV: STATIONS_ID;MESS_DATUM;QN_8;WW;WW_Text;eor). One sample is that station's chronological series of manual ww codes 0-99 in the hourly-cadence era, with -1 rows dropped.
- Estimated samples: 200
- Estimated primary values: 25,000,000
- Estimated download bytes: 287,000,000
- Estimated primary bytes: 25,000,000
- Decode path: curl the zips -> zipfile -> latin-1 text -> split(';') -> int(WW) -> keep 0..99 (drop -1; skip or reject wawa 100-199 rows, which come from automatic stations) -> uint8. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: present_weather_code
- Instrument line: dwd_synop_human_observer
- Archive collection: dwd_cdc_opendata
- Novelty evidence: --type present_weather_code gives 0 families, and there are no registry or ledger hits for weather_phenomena or present weather. The archive dwd_cdc_opendata holds one family (sunshine_duration), plus total_cloud_cover_okta from the same CDC tree. Those are different product directories and quantities, not column slices of the same files. Statistically this is a ~100-symbol categorical code with strong persistence, unlike the 0-60 minute or 0-8 okta lattices.
- Homogeneity: Keep only manual-observer ww (0-99). Exclude the automatic-station wawa code table (100-199, e.g. station 00096), which is a different code system. The cadence changes from 3-hourly to hourly around 1980 at station 00003. Restrict each station to its hourly-cadence era, or keep cadence-consistent segments only. One code table and one observing practice throughout.
- Risks: This would be a third family from the DWD CDC hourly tree; a judge might see archive concentration, though the quantity is distinct. Extraction ratio is poor: about 287 MB of zipped text, mostly the long WW_Text column, for about 25 MB kept. The builder can restrict to long manual-era stations to cut the download. Categorical codes could be called non-numeric; WMO 4677 is ordinal by decade, like oktas. The sample count depends on how many stations have a substantial manual era: of 303 historical files, 64 end before 2000 and the rest run to 2000 or later, often switching to wawa.
- Probe evidence: The directory listing has 303 historical zips totalling 286.7 MB. Station 00003 (1.5 MB zip, 1950-2011): 346,747 rows, 105,400 of them -1. Top codes: 10:37.7k, 0:35.7k, 2:35.5k, 3:15.2k, 1:15.1k, 21:14.0k, 5:11.0k, 60:10.3k, 61:9.8k, 25:9.1k, 63:7.4k. That leaves 241,347 valid 0-99 values with zlib-9 2.62x and xz 2.82x, so not trivially compressible. Rows per year rise from about 2,200-2,900 (3-hourly) before 1980 to about 8,700 (hourly) after. Station 00096 (2019-2025) is automatic wawa (100-189) with 64% -1, so it would be excluded.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_004227_403516.jsonl`).
