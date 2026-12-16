# NOAA GOES-R ABI flood detection daily composites: WaterDetection uint8

This recipe collects the full `WaterDetection` rasters of the operational
NOAA/NESDIS STAR GOES-R ABI 1-km flood detection product, daily composite
variant (`ABI-Flood-DCOM`, algorithm version `v1r1`). It keeps the stored uint8
codes unchanged and emits one sample per AOI and day.

The product mixes surface classes with a numeric ramp:

| code | meaning |
|---|---|
| 1 | no valid data (`_FillValue`, GDAL_NODATA) |
| 15 | floodwater without fraction retrieval |
| 16 / 17 | bare land / vegetation |
| 20 / 27 | snow-ice / river-lake ice |
| 30 | cloud |
| 38 | supra-snow/ice water, mixed ice and water, melting ice |
| 50 | shadow |
| 99 | normal (permanent) water, including ocean |
| 100..200 | retrieved sub-pixel flood water fraction, percent = code - 100 |

## Scope

The 15th of each month from 2025-09-15 to 2026-08-15 (one full seasonal
cycle), for all four AOIs of the product. That gives 48 samples and
601,470,000 bytes:

| AOI | platform | grid (rows x cols) | extent |
|---|---|---|---|
| AOI001 | GOES-18 (West) | 2800 x 1900 | 22.5..50.5 N, 125..106 W (western CONUS) |
| AOI002 | GOES-19 (East) | 3600 x 4100 | 14.5..50.5 N, 106..65 W (eastern North America, Gulf, Caribbean) |
| AOI003 | GOES-19 (East) | 1450 x 4350 | 0..14.5 N, 92.5..49 W (Central America, northern South America) |
| AOI004 | GOES-19 (East) | 5050 x 4700 | 50.5..0 S, 81.5..34.5 W (South America) |

The candidate card called these the "four CONUS AOIs". The GeoTIFF
tiepoints and metadata show that only AOI001 and part of AOI002 are CONUS.

The archive (`ABI-Flood-Day-TIF/` in `noaa-goes18` and `noaa-goes19`) starts
on 2025-08-25 and has one file per AOI per day. The exception is 2025-10-19,
which was reprocessed and has duplicates; it is avoided. The pinned dates have
no duplicates. Hourly products (`ABI-Flood-Hourly`) are not used.

Homogeneity: one product, one algorithm version, one variable, one code table,
and one 0.01-degree lat/lon grid design. AOI001 comes from GOES-18 and
AOI002-004 from GOES-19. Both are identical GOES-R ABI instruments processed by
the same STAR flood algorithm. If one platform is required, restricting to
AOI002-004 gives 36 samples and 537,630,000 bytes.

## Source and license

Public anonymous NOAA Open Data Dissemination buckets on AWS. The AWS registry
entry `noaa-goes` says NODD data "are open to the public and can be used as
desired" and requests attribution. The product is a NOAA operational product
(NESDIS/OSPO, NCCF, `production_environment` prod). The GeoTIFFs carry no
`license` attribute. The 'Unclassified data. Access is restricted to approved
users only.' boilerplate found in GOES-R L2 NetCDF files is absent from their
GDALMetadata.

## Decode

Pure standard library (`scripts/flood.py`):

- classic little-endian TIFF with a single IFD placed after the pixel data
- Compression 1, BitsPerSample 8, SamplesPerPixel 1, Photometric 3 (palette;
  the colormap is ignored), strips of 4 rows (AOI001) or 1 row (AOI002-004)
- grid, pixel scale, tiepoint and GDALMetadata (title, version, platform,
  bounds, `_FillValue`, code table, date) are checked against pinned values
- every pixel must be in {1,15,16,17,20,27,30,38,50,99} U [100,200]
- a raster where one code covers >= 80 % of pixels, or that has fewer than 8
  distinct codes, is fatal

The build concatenates strips by `StripOffsets` and counts codes with
`collections.Counter`. The verify step uses a separate `memoryview` IFD
walker: it requires gap-free strips, slices one contiguous pixel block,
histograms with `bytes.translate`/`bytes.count`, and byte-compares every
sample. A synthetic TIFF self-test (partial last strip, one-row strips,
out-of-order strips, compressed and 16-bit rejection) runs first.

Range probes on 2025-09-15, 2026-01-15, 2026-03-15 and 2026-07-15 found the
most common code (99 or 16/17) at 33-58 %. The 100..200 ramp covered about
0.1-1 % of pixels, with 85-92 distinct codes per raster and fill near 0. The
exact per-sample fractions are recorded in the index.

## Run

```bash
bash staging/noaa_goes_abi_flood_dcom_water_detection_u8/download.sh   # 603,701,268 bytes
bash staging/noaa_goes_abi_flood_dcom_water_detection_u8/build.sh
bash staging/noaa_goes_abi_flood_dcom_water_detection_u8/verify.sh
```

`discover.sh` rebuilds `scripts/inventory.tsv` from the per-day S3 listings.
It is used only by the author, and its output hash is pinned in
`scripts/flood.py`. Logs go to `.data/logs/noaa_goes_abi_flood_dcom_water_detection_u8/`.
