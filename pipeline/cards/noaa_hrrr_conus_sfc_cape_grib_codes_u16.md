# NOAA HRRR (3-km Convection-Allowing Model, NODD AWS) CONUS Surface-Based CAPE Analysis Fields at 21 UTC, Summer 2024 (Daily Jun-Aug), Native GRIB2 Complex-Packed Integer Codes (10 J/kg, nbits 10) as UInt16

- Candidate id: `noaa_hrrr_conus_sfc_cape_grib_codes_u16`
- Width: uint16
- Quantity: Surface-based convective available potential energy from the HRRR model analysis (f00) on the 1799x1059 Lambert-conformal 3-km CONUS grid. The values are the native GRIB2 packed integers X with CAPE = X*10 J/kg (R=0, E=0, D=-1), recovered by undoing template-5.3 group packing and second-order spatial differencing.
- Source: https://registry.opendata.aws/noaa-hrrr-pds/
- Resources: https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.20240715/conus/hrrr.t21z.wrfsfcf00.grib2, https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.20240715/conus/hrrr.t21z.wrfsfcf00.grib2.idx, https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.YYYYMMDD/conus/hrrr.t21z.wrfsfcf00.grib2 (byte range of the 'CAPE:surface' message from the matching .idx)
- License: NOAA NODD open data (LicenseRef-NOAA-NODD-Open-Data)
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-hrrr-pds.yaml
- License quote: NOAA data disseminated through NODD are open to the public and can be used as desired. ... NOAA requests attribution for the use or dissemination of unaltered NOAA data. However, it is not permissible to state or imply endorsement by or affiliation with NOAA.
- Natural record: One complete GRIB2 message: the surface CAPE field of one HRRR 21 UTC analysis (1,905,141 grid points), emitted in native scan order as one uint16 sample.
- Estimated samples: 92
- Estimated primary values: 175,272,972
- Estimated download bytes: 105,000,000
- Estimated primary bytes: 350,545,944
- Decode path: curl the .idx (~12 KB) for each day, take the 'CAPE:surface' line's offset and the next line's offset, and range-GET only that message (~0.9-1.2 MB). In pure Python, parse sections 3 (template 3.30, 1905141 points), 5 (template 5.3: nbits 10, NG groups, group-width/length descriptors, order-2 spatial differencing, extra-descriptor octets) and 6 (bitmap indicator 255 = none). Then decode section 7: sign-magnitude h1/h2/hmin, group references, widths and lengths (each byte-aligned), MSB-first bit-packed values; add hmin and integrate the second-order differences. Emit X as uint16 LE. I validated a ~40-line stdlib probe decoder on 4 messages: it produces exactly 1,905,141 values with sane ranges.
- Novelty kind: new_source
- Measurement type: sim_atmos_field
- Instrument line: noaa_hrrr_v4_3km_convection_allowing_model_grib2_complex_packed
- Archive collection: noaa_nodd_hrrr_aws
- Novelty evidence: novelty.py --url noaa-hrrr-bdp-pds and the terms hrrr/cape/'convective available' match no recipe, registry row, ledger row or downstream family; the only 'cape' hits are unrelated substrings (Capella). sim_atmos_field has 5 members: ERA5 f32, E3SM-MMF f64, GEOS-Chem f64, CESM2 precip f32, and ECMWF IFS vo500 GRIB simple-packed u16. None is a convection-allowing regional model, and none is a CAPE or thermodynamic-instability field. This is new source and new quantity within simulated atmosphere fields.
- Homogeneity: One field (CAPE, surface level), one model (HRRR v4, 2024), one cycle hour (21 UTC analysis f00), one season (Jun 1 - Aug 31 2024), one packing scale (D=-1, 10 J/kg lattice). The builder must reject any message whose R/E/D/nbits/template deviate. One scalar series; no siblings (do not add VIS/GUST/REFC from the same files).
- Risks: (1) Strict v2: this is a dense 2-D model field. The 21Z summer probes show 13-30% exact zeros, a skewed exponential-like distribution, value entropy 6.1-7.9 bits and zlib 2.3-3.3. Possible near neighbours are other spatially smooth u16 rasters (ECMWF vo500 codes, SoilGrids, displacement maps); not measured with zlsim. (2) Width honesty: GRIB nbits=10, so codes span 0-~700. u16 is the smallest standard container, as for 12/14-bit detector data. (3) Template-5.3 decoding is more involved than the simple packing of the accepted ECMWF recipe; the builder should self-test against the probe decoder and check that the summed group lengths equal npts. (4) Winter or night hours would push zero fill past 80%, so keep to summer 21Z.
- Probe evidence: HRRR idx 20240708 t12z wrfsfcf01: 170 messages, CAPE:surface at msg 105. Section 5 of CAPE: template 3, R 0.0, E 0, D -1, nbits 10, no bitmap; grid template 30, 1,905,141 points. Decoded with a pure-stdlib template-5.3 decoder: 20240715 21z f00: 1,221,230 B message, min 0, max 700, p50 83, p90 362, 13.2% zeros, 690 distinct, H 7.88, zlib 2.26. 20230810 21z f00: 15.7% zeros, max 582, H 7.55. 20240620 18z: 30.5% zeros, H 6.12. For comparison (REFC 12z: 92.5% zeros, so rejected as a field choice). Range requests return 206 on the bucket. Probe transfer is about 6 MB.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_042815_514404.jsonl`).
