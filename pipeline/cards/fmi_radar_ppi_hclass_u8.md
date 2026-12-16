# FMI Open Radar Data (AWS fmi-opendata-radar-geotiff, CC BY 4.0): Korpo (fikor) C-Band Dual-Pol Radar 0.5° PPI Hydrometeor Classification (HCLASS, QC), Native UInt8 Class Codes on the 2003x2003 250 m TM35FIN Grid, One 5-Minute Scan per Sample, 2025-2026

- Candidate id: `fmi_radar_ppi_hclass_u8`
- Width: uint8
- Quantity: Per-pixel dual-polarization hydrometeor class code from the lowest PPI after FMI QC: 0 no signal, 1 non-meteorological, 2 rain, 3 wet snow, 4 dry snow, 5 graupel, 6 hail; 255 = GDAL NoData outside the 250 km coverage disc
- Source: https://en.ilmatieteenlaitos.fi/radar-data-on-aws-s3
- Resources: https://fmi-opendata-radar-geotiff.s3.amazonaws.com/?list-type=2&prefix=2025/07/15/fikor/, https://fmi-opendata-radar-geotiff.s3.amazonaws.com/2025/07/15/fikor/202507150030_fikor_ppi_0.5_hclass_qc.tif, https://en.ilmatieteenlaitos.fi/radar-data-on-aws-s3
- License: CC BY 4.0
- License evidence: https://en.ilmatieteenlaitos.fi/radar-data-on-aws-s3
- License quote: The data is licensed by the Creative Commons Attribution 4.0 International license (CC BY 4.0).
- Natural record: One 5-minute single-radar PPI product file <yyyymmddHHMM>_fikor_ppi_0.5_hclass_qc.tif: a 2003x2003 uint8 raster (4,012,009 values)
- Estimated samples: 100
- Estimated primary values: 401,200,900
- Estimated download bytes: 12,000,000
- Estimated primary bytes: 401,200,900
- Decode path: curl each pinned GeoTIFF (key, size, ETag, version id); parse TIFF IFD with struct; tiles 512x512, Compression=5 (LZW), Predictor=1, 8 bits/sample, 1 sample; decode LZW tiles in pure Python (same decoder pattern as the accepted fmi_radar_ppi_vrad_u8 recipe, same bucket/product layout), crop edge tiles, emit the raster unchanged as uint8 rows north→south. Validate ImageDescription 'COMP:HCLASS:PPI:elangles(0.5)', GDAL UNITS=HCLASS, NoData 255, Software 'Rack_fmi.fi 10.7', and that all codes are in {0..6,255}.
- Novelty kind: new_quantity
- Measurement type: weather_radar_hydrometeor_classification
- Instrument line: fmi_cband_radar
- Archive collection: fmi-opendata-radar-geotiff.s3.amazonaws.com
- Novelty evidence: novelty.py --url fmi-opendata-radar-geotiff: same host only (fmi_radar_ppi_vrad_u8 = radial velocity, a different product file and quantity); --terms hclass hydrometeor: only the Parsivel disdrometer card. --type weather_radar_hydrometeor_classification: 0. Vocabulary has weather_radar_precip/velocity/polarimetric/echo_top/signal_quality but no radar hydrometeor classification at any width. The rejected unidata_nexrad_level2_ktbw_milton_rhohv_u8 was continuous RHOHV codes (clone of SEVIR VIL); this is a 7-class categorical field.
- Homogeneity: One radar (fikor), one elevation (0.5°), one product (hclass_qc), one Rack software version (10.7, pinned via TIFF Software tag), one grid (EPSG:3067 2003x2003 250 m), one 7-class code table. Scans season-balanced across 2025-03..2026-03 (hclass present at fikor/fivim/fiuta since at least 2025-03-05; absent in the 2024 prefix layout).
- Risks: (1) Possible Strict v2 similarity with the MRMS PrecipFlag card (both categorical precipitation-type maps); one could shadow the other. (2) Code 0 (no signal) dominates quiet scans, but 21.6% of every raster is 255 NoData so code 0 cannot exceed ~78.4%, under the 80% fill warning; scan selection should still prefer echo-bearing scans as the vrad recipe did. (3) Same bucket and selection pattern as the accepted vrad recipe; judge may ask that the scan list differs (product files differ either way). (4) Very low cardinality (7 codes + nodata).
- Probe evidence: S3 listing (2026-12-16) of 2025/07/15/fikor/ shows hclass_qc files of 53,992-61,187 bytes; hclass present on 2025-03-05, 2025-10-10, 2026-02-10 (fikor) and 2025-07-15 (fivim, fiuta). 8 KiB header range of 202507150030_fikor_ppi_0.5_hclass_qc.tif: 2003x2003, BitsPerSample 8, Compression 5 (LZW), tiles 512x512, ImageDescription 'COMP:HCLASS:PPI:elangles(0.5)', Software 'Rack_fmi.fi 10.7', GDAL UNITS HCLASS, GDAL_NODATA 255. FMI page documents 'rain classification (hclass), conversion: 0=no signal, 1=non met, 2=rain, 3=wet snow, 4=dry snow, 5=graupel, 6=hail'.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_024845_344642.jsonl`).
