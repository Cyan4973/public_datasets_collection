# NOAA NDBC Historical Spectral Wave Data (US Government public domain): Per-Frequency First Normalized Polar Fourier Coefficient r1 (directional-spreading parameter, archived as integer hundredths 0-100) from Directional Wave Buoys, Station-Year Hourly Time x 47-Band Grids, 2023-2025, UInt8

- Candidate id: `noaa_ndbc_swr1_wave_spreading_r1_u8`
- Width: uint8
- Quantity: r1: the first normalized polar coordinate of the Fourier coefficients of the directional wave spectrum, per frequency band (0.02-0.485 Hz, 47 bands). It measures directional spread: 1 = unidirectional, 0 = isotropic. NDBC archives it natively as integer hundredths (0-100) in the swr1 files.
- Source: https://www.ndbc.noaa.gov/data/historical/swr1/
- Resources: https://www.ndbc.noaa.gov/data/historical/swr1/, https://www.ndbc.noaa.gov/data/historical/swr1/41002j2022.txt.gz, https://www.ndbc.noaa.gov/data/historical/swr1/51101j2024.txt.gz
- License: U.S. Government public domain (NOAA/NWS NDBC)
- License evidence: https://www.weather.gov/disclaimer
- License quote: The information on National Weather Service (NWS) Web pages are in the public domain, unless specifically noted otherwise, and may be used without charge for any lawful purpose so long as you do not: 1) claim it is your own ... 2) use it in a manner that implies an endorsement or affiliation with NOAA/NWS (same basis recorded in the accepted noaa_ndbc_swdir_wave_direction_alpha1_u16 manifest)
- Natural record: One NDBC station-year swr1 file (<station>j<year>.txt.gz): one buoy's full year of hourly or half-hourly r1 spectra. The sample is the row-major time x 47-band integer grid, matching the accepted alpha1 u16 recipe's sample shape.
- Estimated samples: 290
- Estimated primary values: 125,000,000
- Estimated download bytes: 145,000,000
- Estimated primary bytes: 125,000,000
- Decode path: download.sh: fetch the swr1 directory listing, select [0-9a-z]{5}j(2023|2024|2025).txt.gz (about 293 files at 102/96/95 per year), and curl each with resume and size/sha256 pins. build.py (stdlib): gzip -> split lines -> skip the '#YY'/'YYYY' header -> per row, the 5 time fields plus 47 integer band values. Validate 0..100 or 999. 999 = missing: drop rows whose bands are all 999, and either map isolated 999 to a 255 sentinel or drop those rows, with one documented policy that verify.sh also checks. Emit uint8 row-major. Reject files whose band count is not 47.
- Novelty kind: new_quantity
- Measurement type: ocean_wave_directional_spreading
- Instrument line: ndbc_directional_wave_buoy_spectral_analysis
- Archive collection: www.ndbc.noaa.gov/data/historical
- Novelty evidence: The same NDBC historical archive has swden (density, f64), swdir (alpha1, u16) and stdmet recipes. swr1 is a different set of files and a different physical quantity. The alpha1 manifest states 'swdir2, swr1, swr2, swden and stdmet are not downloaded', and no recipe or registry row mentions swr1/r1. novelty.py --type ocean_wave_directional_spreading --archive www.ndbc.noaa.gov/data/historical: 0 same-type members. The archive matches only the 64-bit stdmet/swden baselines. No 8-bit wave family exists in the local or downstream lists.
- Homogeneity: One quantity, one integer-hundredths lattice and one 47-band frequency grid for all files from 2023-2025 (checked 2005, 2022 and 2024 files: 52 columns each). Mixed hourly and half-hourly cadence occurs between stations (9,071 vs 17,512 rows/yr); the unit and processing are unchanged. Only r1 is proposed: r2, alpha2 and swden are siblings or different files and are deliberately excluded.
- Risks: (1) Strict v2: H0 is about 6.3 bits over 0-100 with noisy low-frequency bands, the same broad shape that made the EM120 seabed image collide with RSTN SRS spectra. Mitigation: the strong lag-47 band structure (low r1 at low/high frequency, about 0.9 near the spectral peak) and the bounded 0-100 alphabet with sentinel give a feature profile unlike radio spectrograms, but this is not proven. (2) The archive is the same as the alpha1 u16 family, so the judge may treat it as a sibling product, although the files and quantity differ. (3) The 999 handling policy must be consistent between build and verify. (4) The size should be capped to 2023-2025 so output stays near 120 MB.
- Probe evidence: The swr1 directory listing returns 1,857 station-year files (1997-2025; 102 for 2022, 96 for 2024, 95 for 2025). Fetched 3 small files (~0.47-0.54 MB gz each). 41002j2022: 9,071 rows x 52 columns, all values integers 1..98, H0 6.26 bits. 51101j2024: 17,512 rows, no missing values. 46042j2005: 8,529 rows with 1,560 '999' missing entries. HEAD 46042j2005.txt.gz -> 200, content-length 472,013.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261220_021618_602018.jsonl`).
