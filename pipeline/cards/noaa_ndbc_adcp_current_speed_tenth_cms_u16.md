# NOAA NDBC Historical ADCP Current Profiles (167 Buoy and Gulf of Mexico Oil-Platform Stations, 2005-2024): Per-Depth-Bin Horizontal Current Speed, Hourly Profiles per Station-Year, Native 0.1 cm/s Lattice as UInt16

- Candidate id: `noaa_ndbc_adcp_current_speed_tenth_cms_u16`
- Width: uint16
- Quantity: Horizontal ocean current speed per ADCP depth bin (SPD01..SPDnn columns), published by NDBC at a 0.1 cm/s resolution. Stored as integer tenths of cm/s, in record order with bins nested inside each hourly profile. Probe range 0-610 (0-61 cm/s), with 22.6% of values above 255.
- Source: https://www.ndbc.noaa.gov/data/historical/adcp/
- Resources: https://www.ndbc.noaa.gov/data/historical/adcp/, https://www.ndbc.noaa.gov/data/historical/adcp/41008a2006.txt.gz, https://www.ndbc.noaa.gov/data/historical/adcp/42395a2020.txt.gz, https://www.ndbc.noaa.gov/data/historical/adcp2/
- License: US Government work (NOAA NDBC), public domain. These are the same terms as the accepted noaa_ndbc_stdmet_historical, noaa_ndbc_wave_spectral_density_f64 and the proposed swdir recipes.
- License evidence: https://www.ndbc.noaa.gov/disclaimer.shtml
- License quote: NDBC data are produced by the U.S. Government and are in the public domain (U.S. federal work, 17 U.S.C. 105); the same basis is cited by the accepted noaa_ndbc_* recipes in datasets/.
- Natural record: One NDBC station-year ADCP file (<station>a<year>.txt.gz). Each row is one hourly (or sub-hourly) profile 'YYYY MM DD hh mm' followed by DEPnn DIRnn SPDnn triplets for up to 20 or more bins. Sample = all valid SPD values of the file in time-major, bin-minor order.
- Estimated samples: 771
- Estimated primary values: 58,000,000
- Estimated download bytes: 288,500,000
- Estimated primary bytes: 116,000,000
- Decode path: Pure stdlib: gzip.open, then split each whitespace line. Use the header to locate the SPDnn columns, drop the 999.0 missing sentinel (and MM if present), take round(float*10) as uint16 LE, and emit one file per station-year. Optionally add auxiliary DEPnn bin depths (u16 m) and DIRnn (u16 deg) for alignment, not as primaries. Reject a file if any non-missing speed is negative, not on the 0.1 lattice, or above 6553.5 cm/s.
- Novelty kind: new_quantity
- Measurement type: adcp_current_velocity
- Instrument line: ndbc_moored_adcp_current_profiler
- Archive collection: ndbc.noaa.gov/data/historical/adcp
- Novelty evidence: novelty.py --terms 'historical/adcp' 'current speed' 'ocean current': no recipe, registry, ledger or downstream match. The NDBC accepted and proposed recipes use stdmet, swden and swdir, not the adcp/ folder. The existing 16-bit adcp_current_velocity member (zenodo_adcp_pd0_i16) is raw RDI PD0 earth-frame velocity components in mm/s from one San Francisco Bay deployment. This candidate is the NDBC-published speed-magnitude profile at a 0.1 cm/s lattice across 167 stations, a different quantity and source. That said, this is the same broad modality (moored ADCP), so the judge may grade it new_content_same_modality.
- Homogeneity: One quantity, unit and lattice (0.1 cm/s speed) and one NDBC processing chain. ADCP hardware differs between buoy-mounted shallow units and deep platform 38/75 kHz units, so bin depth and spacing vary. Speed semantics and lattice are identical. If the judge objects, restrict to one station class (e.g. 42xxx Gulf oil-platform ADCPs). Keep direction out of the primary (it is degrees, already represented by the swdir candidate).
- Risks: (1) Strict v2: this is a moderately compressible u16 lattice (zlib 1.61, order-0 entropy 8.6 bits), the regime where some hydro-met u16 series collided with unrelated families (the austin ITMF vs NICER PI case). The bin-nested profile structure may help, but the pass chance is roughly 40%. (2) Width honesty: 77% of probe values are below 256. The high byte carries information in about 23% of words, so the series is not hollow, but low-speed stations may skew lower. (3) The 999.0 missing sentinel is frequent (17,441 of 74,120 slots in the probe file); dropping per value breaks bin alignment, so emit an auxiliary bin-index or DEP series. (4) Small files: the smallest station-years are 26K gz. Drop files with fewer than 1,000 valid values so the median floor stays safe; the median file is 96K gz, about 20k values.
- Probe evidence: Directory listing live: 771 *.txt.gz files from 167 stations, 288.5 MB total, median 96K, largest 4.5M (42395a2019/2020). adcp2/ has 13 more files. Fetched one small file, 41008a2006.txt.gz (275K): header 'YYYY MM DD hh mm DEP01 DIR01 SPD01 ...' with 65 columns, 4,360 rows, 56,679 valid speeds, min 0, max 610 tenths, H 8.60 bits, zlib 1.61, sentinel 999.0 in 17,441 slots; directions are integer degrees, speeds have one decimal.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_063659_316149.jsonl`).
