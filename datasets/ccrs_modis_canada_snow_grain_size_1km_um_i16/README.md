# CCRS MODIS/Terra snow grain size over Canada (1 km, int16 µm)

Optical effective snow grain size, in integer micrometres, from the Canada
Centre for Remote Sensing (CCRS, Natural Resources Canada) MODIS/Terra 250 m
albedo/BRDF processing chain (v1.2.x). It is retrieved with the
Kokhanovsky-Zege analytical snow BRDF model fitted to 10-day clear-sky
composites, then averaged over 4x4 pixels to a 5700x4800 grid at 1 km
(Lambert Conformal Conic, Canada and neighbouring areas). Source: Registry of
Open Data on AWS, `s3://ccrs-modis-albedo` (CC BY 4.0).

## Scope

There are 18 whole 10-day composites, one sample each: the composites starting
**Mar 11** and **Apr 1** of 2001, 2004, 2007, 2010, 2013, 2016, 2019, 2022 and
2024. Each sample is the full-resolution IFD 0 of the published
Cloud-Optimized GeoTIFF (`Terra_MODIS_Snow_GrainSize_1.0km_YYYYMMDD.tif`),
4800 rows x 5700 columns of little-endian int16, so 54,720,000 bytes. In
total that is 984,960,000 bytes, under the 1 GB cap. A 19th whole raster
would not fit, and the protocol forbids tiling.

Why spring only: in Dec/Jan the polar night leaves the domain largely without
retrievals (a 2020-12-01 overview probe measured 84% zeros). The Feb 21 -
Apr 21 window has the most snow with retrievals. 2025 is excluded because
its objects were written in a later batch (2026-02-13) with a different
GeoTIFF key layout from 2000-2024 (2025-12-04..06). 2000 is excluded because
Terra science data only start in late Feb 2000.

`sources.tsv` pins the plan (key, S3 multipart ETag, size, LastModified).
`discover.sh` / `scripts/discover.py` resolved it on 2026-12-22 from anonymous
ListObjectsV2 pages.

## Values and missing data

- 0 is the dominant value. It merges no snow, water, outside the domain and
  no retrieval. The file has no GDAL_NODATA tag, and the CCRS documentation
  does not spell out the 0 code; this meaning is inferred from the data. 0 is
  kept in place and never stripped or remapped. The per-sample zero share is
  in the index. Realized range over the 18 samples: 0.382 (2019-03-11) to
  0.486 (2010-04-01).
- A composite with a zero share of 0.80 or more is dropped (listed in
  `filtered/<id>/build_stats.json`). None was dropped.
- Non-zero values run from a per-file minimum of 51-84 µm to a per-file
  maximum of 2142-2499 µm; no sample has any value in 1-50 µm. The most frequent
  non-zero value is 299-449 µm per file (mostly 350-450 µm). Each file has 2,013-2,416 distinct values. 90.8-98.8% of
  non-zero values exceed 255 (per file), so the int16 width is honest.
- Negative values or values above 2600 µm (possible fill codes) are fatal in
  build and verify. If they ever appear, they must be documented, not
  remapped. None occur in the 18 samples.

## Pipeline

- `download.sh`:
  - checks that the AWS registry YAML (`ccrsmodisalbedo.yaml`) still says
    CC BY 4.0;
  - re-lists the 9 year prefixes and requires every pinned key to be unchanged
    (same ETag and size), because the producer reprocesses semi-annually;
  - fetches each whole file (12.5-19 MB, 275,853,186 bytes in total) with
    resumable curl;
  - checks the exact size, recomputes the S3 multipart ETag (MD5 of the
    8 MiB part MD5s, a full-content check) and checks the IFD-0 structure.
- `build.sh` works only from local files. It decodes IFD 0 with
  `scripts/ccrs_cog.py`: classic LE TIFF, 120 tiles of 512x512, ZSTD via the
  stdlib `compression.zstd`, Predictor 2 undone per tile row as a running sum
  mod 2^16 read as int16, and the right/bottom edge-tile padding cropped. It
  then requires that min/max/mean/stddev equal the file's own exact GDAL
  statistics (`STATISTICS_APPROXIMATE=NO`). All 18 files match.
- `verify.sh` decodes again with an independent reader
  (`scripts/verify_samples.py`: separate TIFF walker, ZstdDecompressor frame
  loop, unsigned predictor undo). It byte-compares the result with each
  sample and re-checks the GDAL statistics, the zero-drop rule, value bounds,
  degeneracy (≥ 500 distinct values, high-byte share, vertical-neighbour
  equality), index fields and manifest totals.

The decoder self-test round-trips predictor-2 tiles with ±32767/-32768
wrap-around, and decodes a synthetic 2x2-tile ZSTD+predictor-2 TIFF with
edge padding byte-exactly.

## Breadth probe

A Strict v2 gate (`zlsim.py gate`) run on the full built output (18
samples) returned **STRONG**, with no sibling clones. The nearest family was
`tr_train:sentinel2_l2a_reflectance_u16` at fdist 0.465, d_bf 0.28, c_top3
0.19. Own best ratio 6.24 (`zl.sparse_num`), gap_pct -2.72. The MODIS i16/u16
MPC rasters (NDVI, GPP, ET) were not among the nearest neighbours.

## License

CC BY 4.0, as stated by the Registry of Open Data on AWS entry managed by
CCRS/CCMEO, NRCan; this is the grant the recipe relies on and checks.
Corroboration: the Government of Canada Open Government Portal record "MODIS
Surface Albedo" (open.canada.ca dataset 28b6d950-a92b-427a-8f20-7adc1415c5dd,
which lists registry.opendata.aws/ccrsmodisalbedo as a resource) publishes the
product under the Open Government Licence - Canada. Cite: Trishchenko, A. P. 2025. *CCRS MODIS albedo over
Canada at 250-m resolution and 10-day intervals.*
