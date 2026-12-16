# NOAA NDBC Historical Spectral Wave Data: Per-Frequency Mean Wave Direction (alpha1, integer degrees true, 0-359) from Directional Wave Buoys, Station-Year Hourly Grids (time x ~47 frequency bands), Native Integer Degrees as UInt16

- Candidate id: `noaa_ndbc_swdir_wave_direction_alpha1_u16`
- Width: uint16
- Quantity: alpha1 = mean direction (degrees from true north, direction FROM which waves come) of wave energy in each frequency band (0.02-0.485 Hz) of the hourly directional wave spectrum, measured by NDBC 3-m/6-m discus and NOMAD buoy motion packages. Integer degrees 0..359; 999 = missing (auxiliary policy: emit as-is or drop rows, builder decides).
- Source: https://www.ndbc.noaa.gov/data/historical/swdir/
- Resources: https://www.ndbc.noaa.gov/data/historical/swdir/, https://www.ndbc.noaa.gov/data/historical/swdir/46026d2022.txt.gz, https://www.ndbc.noaa.gov/faq/measdes.shtml
- License: US Government public domain (NOAA National Weather Service / NDBC)
- License evidence: https://www.weather.gov/disclaimer
- License quote: The information on National Weather Service (NWS) Web pages are in the public domain, unless specifically noted otherwise, and may be used without charge for any lawful purpose so long as you do not: 1) claim it is your own ...
- Natural record: One NDBC station-year swdir file (e.g. 46026d2022.txt.gz): hourly rows x ~47 frequency columns, emitted row-major as stored (same station-year grid record kind as the accepted noaa_ndbc_wave_spectral_density_f64 recipe).
- Estimated samples: 102
- Estimated primary values: 44,000,000
- Estimated download bytes: 72,000,000
- Estimated primary bytes: 88,000,000
- Decode path: curl the .txt.gz per station-year from the directory listing (regex [0-9a-z]{5}d2022.txt.gz). Python gzip plus whitespace split: skip '#' header lines, drop the first 5 date/time columns, int(float(tok)) each value (all values are N.0), validate range 0..359 or 999, then struct.pack('<H') row-major. Band count comes from the header (47 for modern buoys); require a consistent band count within a file.
- Novelty kind: new_quantity
- Measurement type: ocean_wave_direction_spectrum
- Instrument line: ndbc_directional_wave_buoy_motion_package
- Archive collection: www.ndbc.noaa.gov/data/historical/swdir
- Novelty evidence: novelty.py --url .../historical/swdir/ matches only sibling NDBC paths: noaa_ndbc_stdmet_historical (64-bit, bulk met incl. a single MWD per hour) and noaa_ndbc_wave_spectral_density_f64 (the swden energy-density files). swdir is a different file family and a different physical quantity (directional distribution per band, circular integer degrees), not a width remap of swden. No 16-bit ocean-wave family exists and no registry history for swdir. The new measurement_type ocean_wave_direction_spectrum shows 0 matches with novelty.py --type.
- Homogeneity: One quantity (alpha1), one unit (integer degrees true), one lattice (1 degree), one generation process (NDBC directional wave processing), one year (2022), all stations. Do NOT add the swdir2 (alpha2) or swr1/swr2 sibling files; one representative series only. Values 0..359 need 9 bits, so u16 is the honest native width (does not fit u8).
- Risks: (1) Same host as two accepted NDBC recipes; the judge may call it a sibling of swden. Mitigation: different file family and quantity, at a different width. (2) Low-frequency bands with little energy carry near-uniform random directions while high bands are coherent (~300 deg), so the series mixes noise and structure; this is circular data with a 359->0 wrap. (3) A few stations have partial years; skip files under a minimum row count. (4) Older buoy types may have fewer bands. Pin 2022 only, where the listing shows 102 station files.
- Probe evidence: Directory listing live (1902 links, 130 stations; 102 files for 2022). HEAD 46026d2022.txt.gz -> 200, content-length 725,227. Decoded file: 10,173 hourly rows x 47 bands = 478,131 values, min 0, max 359, 360 distinct values, 0% 999 in that file, mode cluster 298-302 deg. zlib-9 ratio on the u16 LE pack is 1.74.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_064430_578327.jsonl`).
