# NOAA MRMS CONUS Surface Precipitation Type (PrecipFlag) Mosaics (2024), GRIB2 Codes UInt8

This recipe collects forty complete CONUS NOAA Multi-Radar/Multi-Sensor (MRMS)
`PrecipFlag_00.00` analysis fields from 2024. Each field is a 0.01 deg grid of
7000 x 3500 = 24,500,000 points. The fields are decoded from the PNG-packed GRIB2
message (data template 5.41) into the 8-bit integer codes that NOAA stores. Each
sample is one field: one GRIB2 message, one `.grib2.gz` object.

- Source: NOAA NODD bucket `s3://noaa-mrms-pds`, prefix `CONUS/PrecipFlag_00.00/`,
  anonymous HTTPS.
- License: NOAA NODD open data. The AWS registry entry says the data "are open to
  the public and can be used as desired". NOAA asks for attribution and forbids
  implying NOAA endorsement. Evidence:
  `https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-mrms-pds.yaml`.
  This is the same evidence used by the accepted `noaa_mrms_conus_echotop18_codes_u16`.

## Quantity and codes

PrecipFlag is MRMS's radar-based classification of surface precipitation type.
The GRIB2 packing uses R = -3, E = 0, D = 0, so flag = X - 3, where X is the stored
code. The recipe emits X unchanged.

The flag table comes from the NSSL "Operational MRMS GRIB2 Tables" page. That page
now answers HTTP 410, so the table was read from the Internet Archive capture of
2023-10-04 (`web.archive.org/web/20231004064831/https://www.nssl.noaa.gov/projects/mrms/operational/tables.php`).
The table row is `209 6 0 PrecipFlag 2-min flag`, with missing = -1 and no coverage = -3.
GDAL's `grib2_table_4_2_local_MRMS.csv` gives the same name: 209/6/0 = `PrecipFlag`, "Surface Precipitation Type".

| stored code X | flag | meaning |
| --- | --- | --- |
| 0 | -3 | outside radar coverage: a nearly static footprint of about 34% of the grid (ocean, Mexico, Canada) |
| 2 | -1 | missing |
| 3 | 0 | no precipitation |
| 4 | 1 | warm stratiform rain |
| 6 | 3 | snow |
| 9 | 6 | convection |
| 10 | 7 | hail |
| 13 | 10 | cool stratiform rain |
| 94 | 91 | tropical stratiform rain |
| 99 | 96 | tropical convective rain |

NSSL notes that "Flag values 2, 4, 5, 8, 9 are not being used at this time". The
codes are categorical labels, not magnitudes. What makes them compressible is the
spatial structure: coherent precipitation regions, with convective cores inside
stratiform shields, set against two large background classes. This follows the same
pattern as the accepted 8-bit class maps (Sentinel-2 SCL, ESA WorldCover, NOAA IMS).
None of those is a precipitation field. The accepted `fmi_radar_ppi_hclass_u8`,
however, is a radar hydrometeor (precipitation-class) raster; see "Nearest accepted
families" below for how it differs and for the measured similarity result.

Probe field (2024-07-08 00:00 UTC, downloaded to /tmp during authoring and not
part of the plan): 8 distinct codes, all documented. Code 0 = 34.1%,
code 3 = 63.0%, code 4 = 2.4%, code 94 = 0.22%, code 9 = 0.13%, code 10 = 0.05%,
code 99 = 0.03%, code 13 = 30 points. The geography checks out. Code 0 covers the
Pacific at 40N 128W, the Gulf at 25N 90W and Mexico at 22N 102W. Inside a 35-45N /
105-85W box there is no code 0 at all, and code 3 covers Kansas and Denver.
Rows run north to south, as in the echo-top recipe.

Fill: code 0 takes a nearly static ~34% of each field, so code 3 (no precipitation)
cannot exceed about 66%. Every field stays under the 80% single-value warning, by the
same argument as the echo-top recipe. verify enforces the < 80% bound for each field.

## Selection

The recipe uses 40 days of 2024, about every 9 days. Some days were picked for
notable weather: winter storms and lake-effect snow, spring tornado outbreaks and
derechos, summer convection, Beryl, Debby, Francine, Helene and Milton, and
atmospheric rivers. Others are routine or quiet days. Target hours rotate through
21, 00, 03, 06, 09, 12, 15 and 18 UTC in day order. Each hour is used five times,
and each hour's five fields span the whole year. This mixes the diurnal convective
cycle with night-time stratiform and snow regimes, instead of a fixed 21Z.

`discover.sh` lists each day prefix (`list-type=2`) and picks the first object at or
after the target time. All 40 objects fell exactly on the target time. The keys are
pinned with size and MD5 (the S3 ETag) in `scripts/plan.tsv`. The regime labels in
the plan describe the day's weather. At the chosen hour, a given storm may be weak
or outside the domain.

There is one product, one grid, one year and one packing regime. All 40 headers
were probed on 2026-12-16 with 2 KiB range GETs, and all are identical: template
5.41, 8 bits, R -3, E 0, D 0, bitmap indicator 255 (no bitmap), and PNG
7000x3500 8-bit grayscale. Download, build and verify all assert this regime and
fail loudly on any change.

Forty fields come to 980,000,000 bytes (24.5 MB per natural record), just under the
1 GB cap. The source offers about 260,000 fields per year, so the cap, not the
source, limits the count. The download is about 8.5 MB, because MRMS PNG-packed
PrecipFlag objects are roughly 100x smaller than the raw field.

## Realized output (build of 2026-12-16)

- 40 samples, 980,000,000 bytes, 24,500,000 uint8 values each. Build and verify both pass.
- Aggregate code counts over all 40 fields:
  0 = 332,509,796; 3 = 602,916,936; 4 = 24,412,001; 6 = 12,339,708; 9 = 478,140;
  10 = 78,913; 13 = 6,755,767; 94 = 458,265; 99 = 50,474.
- Code 2 (missing, flag -1) never appears in any field. It stays in the allowed set
  because the table documents it. No undocumented code was observed.
- Per field (recomputed from `index/<id>/samples.jsonl`):
  - code 0 (no coverage): 33.70% (20240815-210000) to 34.96% (20240708-090000);
  - largest single-code share: always code 3, from 53.4% (20240109-210000) to 64.1%
    (20241020-180000);
  - precipitation points (all codes except 0, 2, 3): 386,080 (20240708-090000) to
    3,128,917 (20240109-210000);
  - distinct codes per field: 5 to 9.
- `zstd -19 -c <file> | wc -c`, measured over all 40 fields: 75,308 bytes
  (20241020-180000) to 226,538 bytes (20240109-210000) per 24.5 MB field, i.e. about
  108x-325x; 5,833,337 bytes for all 40 (about 168x). The content is mostly the large
  background regions plus coherent precipitation shapes.

## Nearest accepted families

- `fmi_radar_ppi_hclass_u8` is also a radar-derived 8-bit precipitation class raster.
  It differs in several ways. It is a single-radar dual-pol hydrometeor class on one
  polar-scan PPI in a 2003x2003 TM35FIN square around Korpo, Finland, with classes
  0-6 and 255. This recipe is a multi-radar CONUS mosaic on a 0.01 deg lat/lon grid,
  with a surface precipitation type taxonomy (stratiform/convective/tropical/snow/hail),
  sparse code values (0..99), and a ~34% static no-coverage footprint. The two are
  similar in kind (categorical radar class maps). Measured Strict v2 result for this
  recipe: verdict OK; best_bf 160.4 (top op `zl.sparse_num`); nearest family
  `physionet_mitbih_annotation_codes_u8` (fdist 0.3695, d_bf 2.44%, c_top3 2.75%,
  not a clone), i.e. `fmi_radar_ppi_hclass_u8` is not the nearest family by that
  measure; no corpus clones, no sibling clones, no fill or interleave warnings.
- `noaa_mrms_conus_echotop18_codes_u16` comes from the same source and product family
  (MRMS), but it is a different quantity: echo-top height codes at 16 bits.
- `noaa_ims_snow_ice_cover_u8`, `sentinel2_l2a_scene_classification_u8` and
  `esa_worldcover_landcover_tiles_u8` are other 8-bit categorical rasters, but none of
  them is a precipitation field.

## Scripts

- `download.sh` fetches the 40 objects (8,510,414 bytes) with resumable curl. For each
  object it checks size, MD5, `gzip -t`, and a full decode against the pinned layout.
  It prints the code histogram of each object.
- `build.sh` decodes each object into
  `samples/<id>/precipflag_codes_u8/<yyyymmdd-hhmmss>.bin` (row-major 3500 x 7000
  uint8, rows north to south). It writes `index/<id>/samples.jsonl`, with per-field
  code counts and GRIB parameters, and `filtered/<id>/field_stats.tsv`.
- `verify.sh` runs `scripts/verify_precipflag.py`. That script re-derives every field
  with an independent GRIB2 walker and a naive per-byte PNG unfilter, and requires
  byte equality. It also rejects codes outside the documented table, degenerate
  fields, coverage-mask instability, fill >= 80%, and a collection that lacks any of
  the main classes. It also checks the manifest totals.
- `scripts/mrms_grib2.py selftest` round-trips synthetic 8-bit grayscale PNGs through
  every filter type (0-4) at several widths, and checks that a corrupted PNG is
  rejected. It runs at the start of download and build. On the real probe field, the
  fast decoder matched the verifier's naive decoder byte for byte. That field had
  46 / 1849 / 612 / 175 / 818 rows of filter types 0 / 1 / 2 / 3 / 4.
- `discover.sh` documents how the plan was resolved. It is not run by download.
