# NOAA MRMS (Multi-Radar/Multi-Sensor) CONUS Surface Precipitation Type (PrecipFlag_00.00) Mosaics, 7000x3500 at 0.01°, Native GRIB2 PNG-Packed (Template 5.41) 8-bit Codes as UInt8, 2024

- Candidate id: `noaa_mrms_conus_precipflag_codes_u8`
- Width: uint8
- Quantity: Per-grid-cell MRMS surface precipitation-type flag, stored code X = flag + 3 (R = -3, E = 0, D = 0): 0 = outside radar coverage (-3), 3 = no precipitation (0), and the MRMS precip classes (warm stratiform rain, snow, convective rain, rain+hail, cool stratiform rain, tropical stratiform/convective mixes)
- Source: https://registry.opendata.aws/noaa-mrms-pds/
- Resources: https://noaa-mrms-pds.s3.amazonaws.com/?list-type=2&prefix=CONUS/PrecipFlag_00.00/20240601/, https://noaa-mrms-pds.s3.amazonaws.com/CONUS/PrecipFlag_00.00/20240708/MRMS_PrecipFlag_00.00_20240708-210000.grib2.gz, https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-mrms-pds.yaml
- License: NOAA NODD open data (U.S. Government work; open to the public, use as desired, attribution requested)
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-mrms-pds.yaml
- License quote: NOAA data disseminated through NODD are open to the public and can be used as desired. (Same evidence accepted for noaa_mrms_conus_echotop18_codes_u16.)
- Natural record: One 2-minute CONUS PrecipFlag analysis field = one GRIB2 message in one .grib2.gz object: 3500 x 7000 = 24,500,000 codes
- Estimated samples: 32
- Estimated primary values: 784,000,000
- Estimated download bytes: 8,000,000
- Estimated primary bytes: 784,000,000
- Decode path: curl pinned .grib2.gz objects (size, ETag/MD5); gzip stdlib; walk GRIB2 sections with struct; section 5 template 5.41, nbits 8, R -3.0, E 0, D 0 asserted; section 7 is a grayscale 8-bit PNG: zlib-inflate IDAT and unfilter scanlines (filters 0-4) in pure Python, reusing the accepted noaa_mrms_conus_echotop18_codes_u16 mrms_grib2.py decoder switched from 16-bit to 8-bit samples. Emit codes X unchanged as uint8, rows north→south.
- Novelty kind: new_quantity
- Measurement type: precipitation_type_classification
- Instrument line: NOAA/NSSL MRMS multi-radar mosaic of the WSR-88D network (PrecipFlag product)
- Archive collection: noaa-mrms-pds.s3.amazonaws.com/CONUS
- Novelty evidence: novelty.py --url noaa-mrms-pds/CONUS/PrecipFlag_00.00: same host only (noaa_mrms_conus_echotop18_codes_u16 = echo-top height, different product files, quantity and width); --terms PrecipFlag 'precipitation type': no matches in recipes, registry, ledger or downstream. --type precipitation_type_classification: 0. Vocabulary has radar precip intensity/VIL/echo-top but no precipitation-type classification.
- Homogeneity: One product (PrecipFlag_00.00), one CONUS 0.01° grid, one packing regime (template 5.41, 8 bits, R=-3, D=0), confirmed identical on 2024-01-15, 04-27, 07-08, 10-09 and 12-15 at 21:00 UTC; recipe should assert it per object as the echotop recipe does. One calendar year, season-balanced dates (winter snow, spring severe weather, summer convection, tropical systems) at a fixed time of day.
- Risks: (1) Possible Strict v2 similarity to the FMI HCLASS card and to IMS snow-category / Sentinel-2 SCL 8-bit maps; extremely compressible (~100x gzip). (2) Fill: code 0 (no coverage) is a ~33.5% static footprint, so 'no precip' (code 3) can reach at most ~66.5%; both stay under the 80% fill warning (same argument as the accepted echotop recipe). (3) NSSL code-table pages answer 410; class mapping must come from the GDAL MRMS local table plus observed data. (4) Only ~32-36 fields fit under the 1 GB cap (24.5 MB each) though the population is ~260k fields/year.
- Probe evidence: S3 ListObjectsV2 (2026-12-16) of CONUS/PrecipFlag_00.00/20240601/ returns 2-minute objects of ~190 KB. 4 KiB range GET of the gz head, partially inflated: 'GRIB', section 3 npts 24,500,000, section 5 template 41 R -3.0 E 0 D 0 nbits 8. Same header confirmed on five 2024 dates at 21:00 UTC (objects 178,577-308,584 bytes via HEAD Content-Length).

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_024845_344642.jsonl`).
