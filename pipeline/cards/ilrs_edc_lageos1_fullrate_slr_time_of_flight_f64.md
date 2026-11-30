# ILRS Full-Rate Satellite Laser Ranging to LAGEOS-1 (CRD v1 .frd, EDC/DGFI-TUM, 2023 daily files): Per-Shot Two-Way Time of Flight (s) Float64

- Candidate id: `ilrs_edc_lageos1_fullrate_slr_time_of_flight_f64`
- Width: float64
- Quantity: Two-way laser pulse time of flight in seconds (CRD record type 10, field 3, picosecond resolution, about 0.039-0.06 s for LAGEOS-1) of every full-rate return from all ILRS stations tracking LAGEOS-1
- Source: https://edc.dgfi.tum.de/pub/slr/data/fr_crd/lageos1/2023/
- Resources: https://edc.dgfi.tum.de/pub/slr/data/fr_crd/lageos1/2023/lageos1_20230104.frd.gz, https://edc.dgfi.tum.de/pub/slr/data/fr_crd/lageos1/2023/
- License: ILRS data are not copyrighted (public, attribution requested)
- License evidence: https://ilrs.cddis.eosdis.nasa.gov/about/cite.html
- License quote: "The ILRS components are funded by their respective institutions. The data and products are not copyrighted; however, in the event that you publish data or results using these data, we request that you include the following citation: Pearlman, M.R., Noll, C.E., Pavlis, E.C. et al. The ILRS: approaching 20 years and planning for the future. J Geod 93, 2161-2180 (2019)."
- Natural record: One daily CRD full-rate file for LAGEOS-1 (lageos1_YYYYMMDD.frd.gz; all stations/passes of that UTC day). Sample = all type-10 time-of-flight values in file order. Exclude the monthly aggregate files (lageos1_YYYYMM.frd.gz), which duplicate the dailies.
- Estimated samples: 316
- Estimated primary values: 26,000,000
- Estimated download bytes: 263,000,000
- Estimated primary bytes: 208,000,000
- Decode path: curl each daily .frd.gz -> gzip -> text lines; keep lines starting '10 ' (CRD range record: sec-of-day, TOF s, system config id, epoch event, filter flag...). Parse field 3 with float() and pack '<d'. Optionally emit field 2 (seconds of day, 12 decimals) as an auxiliary epoch series. Ranges are full-rate, so all records are kept, including filter-flag noise points per CRD flag (document the policy: keep all or keep filter_flag==2).
- Novelty kind: new_modality
- Measurement type: satellite_laser_ranging_tof
- Instrument line: ILRS SLR station network (multi-station kHz/10 Hz Nd:YAG ranging), LAGEOS-1 target
- Archive collection: ilrs_edc_dgfi_fr_crd
- Novelty evidence: novelty.py --url .../fr_crd/lageos1/2023/ --terms 'laser ranging' lageos ilrs crd: no URL matches; the only term hit is an unrelated 'crd' in met_open_access_paintings_u8. --type satellite_laser_ranging_tof --archive ilrs_edc: 0. Nothing from EDC/ILRS/SLR exists in datasets, staging, the registry, the ledger or downstream. Closest vocabulary entries, laser_range (aerial lidar points) and intersatellite_ranging (GRAIL KBR), are different instruments and quantities.
- Homogeneity: One target (LAGEOS-1, about 5,900 km altitude), one quantity (two-way TOF in s), one file format and lattice (12 decimals = 1 ps). Stations differ in laser rep rate (10 Hz to 2 kHz) and noise, but unit, scale and generation process are identical. Do not mix in other satellites (different TOF ranges): those would be separate families.
- Risks: EDC returned the whole file for a Range request (HTTP 200, 1,202,568 B), so download.sh cannot resume with -C -. Use whole-file retries and pin sizes from the directory listing (the listing HTML is JS-rendered, so parse the href/size rows). The license is a 'not copyrighted' statement rather than a formal licence, and EDC hosts the data under ILRS (DGFI-TUM mirror of CDDIS). Time of flight within a pass is a smooth range curve plus noise; zlsim may compare it to sorted timestamp families, but the values are not monotonic across passes. Daily volume varies 20 KB to 6.5 MB gz.
- Probe evidence: The EDC directory listing works anonymously: /pub/slr/data/fr_crd/lageos1/ covers 2008-2026, and 2023 has 316 daily files totalling 263.06 MB plus 12 monthly aggregates. Fetched lageos1_20230104.frd.gz (1.2 MB): 120,595 lines, 118,069 type-10 records, 118,055 distinct TOF strings, 12 decimals (115,784) or 13. Header H1 'CRD 1 2023'; stations include CHAL 7237. Ratio is about 98k TOF values per MB gz, so 2023 gives about 26M values and 208 MB f64.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_011514_846724.jsonl`).
