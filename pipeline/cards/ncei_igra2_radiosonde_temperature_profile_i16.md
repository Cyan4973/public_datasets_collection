# NOAA NCEI Integrated Global Radiosonde Archive v2 (IGRA2): Per-Station Period-of-Record Radiosonde Ascent Temperature Profiles (all reported levels in ascent order, sounding after sounding), Native Tenths of a Degree Celsius as Int16, One Station File per Sample

- Candidate id: `ncei_igra2_radiosonde_temperature_profile_i16`
- Width: int16
- Quantity: Air temperature reported at each radiosonde sounding level (surface, mandatory, significant and tropopause levels), column TEMP of the IGRA2 data format. Integer tenths of a degree Celsius on the native 0.1 degC lattice. Missing (-9999) and QC-removed (-8888) levels are dropped, as are wind-only levels.
- Source: https://www.ncei.noaa.gov/products/weather-balloon/integrated-global-radiosonde-archive
- Resources: https://www.ncei.noaa.gov/data/integrated-global-radiosonde-archive/access/data-por/, https://www.ncei.noaa.gov/data/integrated-global-radiosonde-archive/access/data-por/USM00072520-data.txt.zip, https://www.ncei.noaa.gov/data/integrated-global-radiosonde-archive/doc/igra2-data-format.txt
- License: U.S. Government work / public domain (NOAA NCEI). NCEI ISO metadata lists only a distribution-liability disclaimer and a citation request, with no use constraints.
- License evidence: https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ncdc:C00975/xml
- License quote: otherRestrictions Distribution liability: NOAA and NCEI make no warranty, expressed or implied, regarding these data ... otherRestrictions Cite as: Durre, Imke; Yin, Xungang; Vose, Russell S. ... (2016) Integrated Global Radiosonde Archive (IGRA), Version 2. ... NOAA National Centers for Environmental Information. DOI:10.7289/V5X63K0Q
- Natural record: One IGRA2 station period-of-record data file (<STATION>-data.txt.zip): every sounding in file order, and within each sounding every level with a valid temperature in reported ascent order.
- Estimated samples: 24
- Estimated primary values: 72,000,000
- Estimated download bytes: 1,200,000,000
- Estimated primary bytes: 144,000,000
- Decode path: zipfile (stdlib) gives one fixed-width ASCII member. Lines starting with '#' are sounding headers; level lines carry TEMP in columns 23-27 (1-based, int, -9999 missing, -8888 removed) per igra2-data-format.txt. Keep valid values as little-endian int16. Probe-verified on data-y2d USM00072520-data-beg2026.txt.zip: 705 soundings, 173,547 levels, 130,424 valid temperatures, range -767..330.
- Novelty kind: new_modality
- Measurement type: radiosonde_temperature_profile
- Instrument line: radiosonde_global_network
- Archive collection: ncei_igra2_data_por
- Novelty evidence: novelty.py --terms igra radiosonde sounding upper-air: no recipe, registry, ledger or downstream family uses IGRA. The only radiosonde item is staging meteofrance_rs_hr_ascent_pressure_pa_i32 (a different source, quantity and width). The measurement type radiosonde_temperature_profile is absent from --vocabulary. met_station_obs, reanalysis_point_series and sim_atmos_field are surface-station or model series, not in-situ vertical ascent profiles.
- Homogeneity: One quantity (TEMP), one unit and lattice (0.1 degC integers) and one archive format across all stations. Each sample is a whole station record. Instrument and practice changes over decades (documented in the IGRA readme) stay within the same quantity and lattice. Pressure, height, humidity and wind columns are not emitted; at most they could be auxiliary.
- Risks: (1) Rights: no explicit license text beyond the US-Government-work basis and the NCEI disclaimer and citation request (the same basis as the accepted GHCN-daily recipes). IGRA2 includes soundings from foreign met services exchanged via WMO/GTS. (2) data-por files are regenerated daily (Last-Modified 2026-12-12), so checksums cannot be pinned. The builder should truncate to soundings dated up to 2025-12-31 and verify that subset, or pin the expected values per station. (3) Download-to-kept ratio is about 10:1 (fixed-width text zips of 42-95 MB per station). Keep the station count around 24 to stay near 1.2 GB. (4) Older decades have only about 10 mandatory levels per sounding, modern ones about 185 levels. That is a natural density change within a record, not a regime mix.
- Probe evidence: Directory listing of data-por returned 2,931 station zips. HEAD (200, -L) gave Content-Length 94,673,194 (USM00072520), 42,266,238 (GMM00010868), 44,659,861 (ASM00094610) and 42,865,699 (JAM00047646). A one-byte range GET returned 206. Inflating the first 128 KB of the USM00072520 POR zip showed the fixed-width 1948 soundings. Full decode of the 3.3 MB 2026 year-to-date file: 130,424 temperatures, 1,059 distinct, value entropy 9.55 bits against 5.57 bits for sequential deltas, 7.1% zero deltas, zlib 1.64. The values form a smooth lapse-rate sawtooth, not noise.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_133658_092158.jsonl`).
