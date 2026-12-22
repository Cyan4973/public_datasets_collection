# NOAA AOML/CoastWatch + OSU Global Dynamic Pelagic Seascapes, 8-Day 0.05-Degree (Kavanaugh et al.; MBON; SEASCAPE_8DAY_360, MODIS-Aqua R2022.0 + HYCOM/GOES/POES/SSMIS inputs): Native netCDF Byte Per-Cell Seascape Class (1-33 flag_values, e.g. subpolar, oligotrophic subtropical gyre, upwelling, ACC nutrient stress; _FillValue 0 = land, cloud gap or ice), One Complete Global 3600x7200 8-Day Composite per Sample, About 30 Composites Spread 2002-08..2026-06, Int8

- Candidate id: `noaa_aoml_coastwatch_seascapes_8day_class_i8`
- Width: int8
- Quantity: Satellite-derived dynamic biogeographic (seascape) class of each 5 km ocean cell, assigned by a hierarchical, topology-preserving (SOM + HMM-style) classifier on SST, SSS, chlorophyll-a, CDOM, nFLH, PAR and ADT anomalies. Native signed byte with values 0 (fill) and 1..33.
- Source: https://cwcgom.aoml.noaa.gov/erddap/griddap/noaa_aoml_seascapes_8day_360.html
- Resources: https://cwcgom.aoml.noaa.gov/erddap/info/noaa_aoml_seascapes_8day_360/index.csv, https://cwcgom.aoml.noaa.gov/erddap/griddap/noaa_aoml_seascapes_8day_360.nc?CLASS%5B(2015-07-04T12:00:00Z)%5D%5B(-89.975):1:(89.975)%5D%5B(0.025):1:(359.975)%5D, https://cwcgom.aoml.noaa.gov/thredds/dodsC/SEASCAPE_8DAY_360/SEASCAPES.nc.html
- License: NOAA/ERDDAP free use and redistribution (U.S. Government NOAA AOML CoastWatch product, ERDDAP license attribute)
- License evidence: https://cwcgom.aoml.noaa.gov/erddap/info/noaa_aoml_seascapes_8day_360/index.csv
- License quote: The data may be used and redistributed for free but is not intended for legal use, since it may contain inaccuracies. Neither the data Contributor, ERD, NOAA, nor the United States Government ... makes any warranty
- Natural record: One complete global 8-day seascape composite: CLASS[time=t][3600 lat][7200 lon], native byte, 25.92 M cells.
- Estimated samples: 30
- Estimated primary values: 777,600,000
- Estimated download bytes: 778,000,000
- Estimated primary bytes: 777,600,000
- Decode path: curl the ERDDAP griddap .nc subset for one time step, CLASS only, full grid at stride 1. The output is netCDF-3 classic ('CDF\x01', confirmed on a probe), so pure-stdlib parsing works: read the header dims, var list and attributes, then the CLASS variable's begin offset, and read 3600*7200 raw bytes in stored lat x lon order (ERDDAP orders latitude ascending). Keep bytes unchanged (fill 0 kept as stored). Assert dtype byte, _FillValue 0, flag_values 1..33 and dims 1x3600x7200.
- Novelty kind: new_modality
- Measurement type: pelagic_seascape_classification_raster
- Instrument line: MODIS-Aqua ocean colour + blended SST/SSS/ADT -> Kavanaugh dynamic seascape SOM/HMM classifier (MBON)
- Archive collection: noaa_aoml_coastwatch_erddap
- Novelty evidence: novelty.py --terms seascape kavanaugh cwcgom returns nothing, and no manifest references cwcgom or seascape. No ocean biogeographic or pelagic habitat classification type is in the vocabulary. The nearest existing families differ in material: climate_classification_map is static land Köppen classes at 0.1 deg, sea_ice_type_classification covers ice only, and coral_bleaching_alert_level is ordinal heat stress. novelty.py --type pelagic_seascape_classification_raster --archive noaa_aoml_coastwatch_erddap returns 0 and 0.
- Homogeneity: One product (SEASCAPE_8DAY_360, single reprocessing R2022.0 dated 2024-09-29) on one fixed global grid, with one class dictionary (flag_values 1..33) and one fill code. Take only 8-day composites; do not mix in the monthly product. Pick time steps by a fixed rule, e.g. every 36th of the 1,088 composites.
- Risks: Byte-level similarity to the Köppen-Geiger u8 class map (also about 30 classes with large uniform regions) is possible under Strict v2. Seascapes are noisier (per-pixel satellite classification with cloud gaps and speckle), and land is fill rather than ocean, but this was not tested. Fill (0) is large, about 55-60% of cells in a hemisphere probe (land, polar night, cloud), but below 80%. The download is uncompressed netCDF-3 (~26 MB per sample, 1:1 with the output). ERDDAP generates files on the fly, so there is no static checksum; pin the time stamps and verify the decoded SHA-256. The license is NOAA/ERDDAP 'free use and redistribution' boilerplate rather than a named CC licence, and an OSU co-producer is listed.
- Probe evidence: ERDDAP info CSV: variable CLASS is byte (time, latitude, longitude), _FillValue 0, flag_values '1..33' with 33 named seascapes; time nValues=1088 from 2002-08-29 to 2026-06-26 (8-day); lat 3600 x lon 7200. A strided CSV probe (stride 40, 2015-07-04, NH) gave 8,100 cells: 59% NaN/fill, 27 classes present, top classes 33, 32, 15, 5, 14, 9. A small .nc subset request returned 47,900 bytes of netCDF-3 classic with byte values {0,3,5,11,13,15,18,21,27}. Time endpoints 2003-01-01 and 2025-06-02 resolve.

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_8bit/scout.20261222_093327_365355.jsonl`).
