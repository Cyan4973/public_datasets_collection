# NOAA GOES-R ABI flood detection daily composite (WaterDetection) uint8 development

## Outcome

Accepted `noaa_goes_abi_flood_dcom_water_detection_u8`, built from the operational
NOAA/NESDIS STAR GOES-R ABI 1-km flood detection daily composite product
(`ABI-Flood-DCOM`, algorithm version `v1r1`).

The recipe emits the full `WaterDetection` raster of each AOI-day as the stored
uint8 codes. Codes 1-99 are surface classes: 1 fill, 15 flood without fraction,
16 bare land, 17 vegetation, 20 snow/ice, 27 river/lake ice, 30 cloud,
38 supra-snow water, 50 shadow and 99 normal water. Codes 100..200 are the
retrieved sub-pixel flood water fraction, where percent = code - 100.

This is the first flood or water-detection product in the corpus at any width,
and the first use of the `ABI-Flood-Day-TIF` NODD prefix. It is not a new
modality: categorical u8 geo-rasters are already represented (Sentinel-2 SCL,
NOAA IMS, ESA WorldCover, JRC GSW occurrence, MRMS PrecipFlag). The novelty is
the source and the quantity (`new_source`).

## Source and rights

- Source: public NOAA Open Data Dissemination S3 buckets `noaa-goes18`
  (AOI001) and `noaa-goes19` (AOI002-004), prefix
  `ABI-Flood-Day-TIF/{YYYY}/{MM}/{DD}/`.
- Inventory: 48 files, 603,701,268 bytes. Key, size and single-part MD5 ETag
  are pinned per file in `scripts/inventory.tsv`, whose SHA-256
  `f0a01920…3ba17` is pinned in `scripts/flood.py`.
- License: the AWS Registry of Open Data `noaa-goes` entry, whose Resources
  list `arn:aws:s3:::noaa-goes18` and `noaa-goes19`, reads: "NOAA data
  disseminated through NODD are open to the public and can be used as
  desired". It requests attribution and forbids implying endorsement.
- The product is a NOAA operational product (DOC/NOAA/NESDIS/OSPO,
  `production_environment` prod, NCCF), i.e. a U.S. Government work.
- Unlike the GOES-R L2 NetCDF files, these GeoTIFFs carry no `license` or
  "restricted" attribute in their GDALMetadata.

## Shape and conversion

- One natural record is one daily-composite GeoTIFF for one AOI and one day.
- Raster shapes (rows x cols):
  - AOI001: 2800x1900 (22.5-50.5N, 125-106W)
  - AOI002: 3600x4100 (14.5-50.5N, 106-65W)
  - AOI003: 1450x4350 (0-14.5N, 92.5-49W)
  - AOI004: 5050x4700 (50.5S-0, 81.5-34.5W)
- The AOIs are non-overlapping and adjacent.
- Pure-stdlib classic little-endian TIFF reader. The IFD sits at the end of the
  file. The reader requires:
  - Compression 1, BitsPerSample 8, SamplesPerPixel 1, Photometric 3 (palette),
    PlanarConfiguration 1, SampleFormat 1, striped layout
  - pinned grid, pixel scale and tiepoint
  - pinned GDALMetadata: title, v1r1 history, platform, `_FillValue` 1,
    scale 1 / offset 0, the exact code table, bounds, date and id
- Strips are concatenated in row order and written unchanged. There is no crop
  and no remap, and the colormap is ignored.
- Every pixel must belong to {1,15,16,17,20,27,30,38,50,99} ∪ [100,200].
- A raster with one code at 80% or more, or with fewer than 8 distinct codes,
  is fatal.
- Excluded: hourly products, and 2025-10-19 (reprocessed duplicates).

## Accepted output

- Primary samples: 48 (4 AOIs x 12 dates, the 15th of each month,
  2025-09-15..2026-08-15)
- Primary values = bytes: 601,470,000
- Sample sizes: 5,320,000 / 6,307,500 / 14,760,000 / 23,735,000 values; median
  10,533,750
- Download bytes: 603,701,268 (99.6% kept)
- Aggregate decoded SHA-256:
  `13d7f5ee2ee6fcc4f30a2898a8fa490b877fe85e05d1b5372ef6a5cdc5db4245`
- Whole-collection code shares:

  | code | meaning | share |
  |---|---|---|
  | 99 | normal water | 45.96% |
  | 17 | vegetation | 31.88% |
  | 16 | bare land | 13.23% |
  | 30 | cloud | 7.36% |
  | 20 | snow/ice | 1.12% |
  | 27 | river/lake ice | 0.14% |
  | 38 | supra-snow water | 0.005% |
  | 1 | fill | 20 pixels in total |
  | 100..200 | water-fraction ramp | 1,790,400 pixels (0.298%), 91 codes present |

- Codes 15 and 50 never occur on these dates.
- Per sample: mode fraction 0.325-0.579, 89-95 distinct codes, ramp count
  6,140-85,848.
- Strict v2: OK. best_bf 18.17 (`zl.range_pack`), gap_pct 29.17. The nearest
  family is `fmi_radar_ppi_vrad_u8` (fdist 0.319, d_bf 0.41, c_top3 0.41). No
  redundant, sibling, fill or interleave flags.

Known weaknesses:
- The data is low entropy: zlib compresses it to 3.6-6.9%.
- Within each AOI the ocean is a static code 99. Between 40% (AOI001) and 66%
  (AOI003) of pixels are identical across all 12 dates, and consecutive months
  share 66-93% of pixels.
- The remaining variation is real land, cloud, snow and flood-fraction change.
- The shape matches the accepted `noaa_ims_snow_ice_cover_u8` monthly-grid
  precedent.

## Judge checks

- **Gate and verify.** `gate.py` passed with no warnings. The judge re-ran
  `verify.sh`: selftest ok, verify ok, with the same aggregate SHA-256, 48
  samples and 601,470,000 bytes.
- **build.sh.** It only calls `flood.py selftest/build` on `.data/downloads`,
  with no network I/O.
- **Independent decode.** A judge-written `struct` TIFF reader decoded 8 source
  files (20251115 and 20260615, all AOIs). Each matched its sample byte for
  byte, and each sample is exactly W*H bytes.
- **Orientation.** Rows run north to south: the AOI001 southern row is all
  ocean (99), and the AOI004 equatorial row is mostly vegetation (17).
- **Ramp cross-check.** For every one of the 48 index rows, ramp_count /
  value_count equals the file's own `flood_pixel_percent` metadata.
- **Ramp shape.** The distribution peaks at 130-140% and 200, with gaps at
  102-114. This looks like a genuine retrieval and not a synthetic pattern.
- **Overlap.** Cross-date overlap was measured on every 7th pixel for each
  AOI.
- **Rights.** The judge fetched `noaa-goes.yaml` from awslabs/open-data-registry
  and confirmed the NODD license line and the goes18/19 bucket ARNs, with no
  requester-pays.
- **GDALMetadata.** The AOI002 20251115 metadata was dumped: it has no license
  or restriction item.
- **Credentials.** A grep of the recipe found none.
- **Novelty.** `novelty.py` on the three URLs and five distinctive terms found
  only this staging recipe. `--type/--instrument/--archive` returned 0 matches.
  The registry has GOES CMI u16, GLM u16 and XRS f32 accepted, and the GOES-16
  cloud-mask u8 attempt rejected for container bytes, which this recipe does
  not emit.
- **Homogeneity.** Mixing GOES-18 (AOI001) with GOES-19 (AOI002-004) is accepted:
  same ABI instrument type, same v1r1 algorithm, same code table and grid
  design, and per-AOI statistics in one regime.
