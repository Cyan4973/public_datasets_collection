# NOAA MRMS CONUS PrecipFlag uint8 development

## Outcome

Accepted `noaa_mrms_conus_precipflag_codes_u8`: 40 complete CONUS NOAA Multi-Radar/Multi-Sensor (MRMS) `PrecipFlag_00.00` analysis fields from 2024 (surface precipitation type), emitted as the native 8-bit GRIB2 codes.

This family is distinct from the accepted `noaa_mrms_conus_echotop18_codes_u16`. That recipe uses the same bucket but a different product file, quantity (echo-top height in km) and width (16 bits). It is also distinct from `fmi_radar_ppi_hclass_u8`, a single-radar polar-scan PPI hydrometeor class in Finland on a 2003x2003 TM35FIN grid. This recipe is a multi-radar WSR-88D mosaic on a 0.01-degree lat/lon grid, with a different taxonomy (stratiform/convective/tropical/snow/hail), sparse code values 0..99, and a static ~34% no-coverage footprint. Because an 8-bit categorical radar class raster already exists, the novelty is labelled `new_content_same_modality`.

The first judge round asked for a text-only repair: stale per-field statistics and a speculative similarity sentence in the README. The repair changed only README.md. The sample bytes are unchanged (for example, 20240109-210000 still has sha256 `d1b77d3d47a175ddcd05cd86f5978ca6c70213278b9ac596b2d8b70e3af597ca`).

## Source and rights

- Source: NOAA NODD bucket `s3://noaa-mrms-pds`, prefix `CONUS/PrecipFlag_00.00/<yyyymmdd>/`, anonymous HTTPS.
- 40 objects pinned in `scripts/plan.tsv` by key, size and MD5 (the S3 ETag). They total 8,510,414 bytes, from 113,121 bytes (2024-10-20 18Z) to 330,931 bytes (2024-01-09 21Z).
- License: NOAA NODD open data. The AWS Open Data Registry entry `noaa-mrms-pds.yaml` says the data "are open to the public and can be used as desired". NOAA requests attribution and forbids implying endorsement. The entry's resource is `arn:aws:s3:::noaa-mrms-pds`, the exact bucket used. The University of Oklahoma commercial licence covers the MRMS software, not the data. This is the same evidence as the accepted echo-top recipe.
- Code table: the NSSL Operational MRMS GRIB2 Tables (Internet Archive capture of 2023-10-04, because the live page answers 410), plus GDAL `grib2_table_4_2_local_MRMS.csv` (209/6/0 = PrecipFlag).

## Shape and conversion

- Natural record: one 2-minute CONUS PrecipFlag analysis, one GRIB2 message in one `.grib2.gz` object. That is 3500 x 7000 = 24,500,000 codes, row-major, rows north to south from 54.995N, columns eastward from 129.995W.
- Decode: gunzip, then walk GRIB2 sections 0-8 and assert the pinned layout on every object: discipline 209, centre 161, grid template 3.0 with Ni 7000 and Nj 3500 at 0.01 degree, product 4.0 category 6 number 0, data template 5.41 with R = -3.0, E = 0, D = 0 and 8 bits, bitmap indicator 255, and a single PNG with IHDR 7000x3500, 8-bit grayscale, no interlace. Then inflate the IDAT and undo PNG filters 0-4 in pure stdlib Python.
- The stored codes X (flag = X - 3) are emitted unchanged as uint8. Nothing is remapped, compacted, overlaid or kept as container bytes.
- Selection: 40 days of 2024, about every 9 days, mixing notable and quiet weather. Target hours rotate through 21/00/03/06/09/12/15/18 UTC, each used five times across the year. Every key falls exactly on hh:00:00.

## Accepted output

- Primary series: `precipflag_codes_u8`, uint8, one series.
- Samples: 40, each 24,500,000 values.
- Primary values and bytes: 980,000,000.
- Aggregate code counts: 0 (no coverage) = 332,509,796; 3 (no precipitation) = 602,916,936; 4 (warm stratiform) = 24,412,001; 6 (snow) = 12,339,708; 9 (convection) = 478,140; 10 (hail) = 78,913; 13 (cool stratiform) = 6,755,767; 94 (tropical stratiform) = 458,265; 99 (tropical convective) = 50,474. Code 2 (missing) never occurs, and no code outside the table occurs.
- Per field:
  - code 0 share: 33.70% (20240815-210000) to 34.96% (20240708-090000);
  - largest single-code share: always code 3, from 53.4% (20240109-210000) to 64.1% (20241020-180000);
  - precipitation points: 386,080 to 3,128,917;
  - distinct codes: 5 to 9.
- zstd -19 per field: 75,308 to 226,538 bytes; 5,833,337 bytes for all 40 (about 168x).
- Strict v2: verdict OK, best_bf 160.4 (top op `zl.sparse_num`), gap_pct 41.52. Nearest is `physionet_mitbih_annotation_codes_u8` (fdist 0.369, d_bf 2.44%, c_top3 2.75%, not a clone). No redundant series, no sibling clones, no fill or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings. 980,000,000 primary values in 40 samples, median 24,500,000 values, width 8.
- `verify.sh`, run by me from `/tmp/autocollect/noaa_mrms_conus_precipflag_codes_u8/`: exit 0 in 1:51.66, `verify OK: samples=40 total_bytes=980000000`. It re-derives every field byte for byte from the MD5-pinned objects with an independent walker and a naive unfilter. build.sh and verify.sh read local files only; a grep found no curl or http in them or in the Python scripts.
- GRIB2 header of 20240506-120000, decoded with my own struct code: 209/6/0, template 5.41, R -3.0, E/D 0, nbits 8, bitmap 255, PNG 7000x3500x8 gray, message length equals the object length.
- Sample bytes read directly:
  - Orientation: row 0 = 55N, partly covered by Canadian radars; row 3499 = 20N, all no-coverage; on the 40N row, coverage spans 129.66W to 66.31W.
  - Class centroids: tropical codes at 29.0N 95.5W for Beryl (2024-07-08 09Z) and 27.9N 83.3W for Milton (2024-10-09 15Z); snow at 46-47N in winter; convection and hail in the Southeast on 2024-01-09.
  - The no-coverage mask disagrees at most 1.39% between fields.
  - Precipitation-mask Jaccard between fields: max 0.26, median 0.037, so no near-duplicates. All 40 sha256 values are distinct.
- README figures: recomputed from the index and the samples; all match, including the zstd sizes I measured on 3 fields. A grep confirms no stale figure from round 1 remains in the README, manifest or scripts.
- Rights: I opened `noaa-mrms-pds.yaml` myself and the license quote matches. A grep of all scripts found no credentials.
- Novelty: `novelty.py` with `--url`, `--terms`, `--type`, `--instrument`, `--archive` and `--vocabulary`. The only same-archive recipe is echotop18 (u16). The 8-bit `weather_radar_hydrometeor_classification` slot already holds `fmi_radar_ppi_hclass_u8`, hence `new_content_same_modality`.
