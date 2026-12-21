# JRC EDO Combined Drought Indicator v4.1.0 — uint8 drought-stage maps

Native uint8 **Combined Drought Indicator (CDI)** class codes from the
Copernicus European Drought Observatory (EDO, JRC), on the 1/24-degree
1824 x 1200 European grid (25 W – 51 E, 22 N – 72 N). One sample = one
complete dekadal (10-day) map. The recipe takes the dekad starting on the 11th
of every month, 2012-01 .. 2025-12: **168 maps, 367,718,400 bytes**.

| code | meaning |
|---|---|
| 0 | No drought |
| 1 | Watch: precipitation deficit (SPI) |
| 2 | Warning: soil-moisture deficit following precipitation deficit (LISFLOOD) |
| 3 | Alert: vegetation stress (fAPAR anomaly) following precipitation / soil-moisture deficit |
| 4 | Recovery to normal condition |
| 5 | Temporary soil-moisture recovery |
| 6 | Temporary vegetation recovery |
| 7 | No data inside LISFLOOD domain (not seen in the probed maps) |
| 8 | Outside LISFLOOD domain (GDAL_NODATA; fixed mask, 61.97% of cells) |

## Source

- Folder: <https://drought.emergency.copernicus.eu/data/Drought_Observatories_datasets/EDO_Combined_Drought_Indicator/ver4-1-1/>
- Files: `cdinx_m_edo_<YYYY>0101_<YYYY>1221_t.zip` for YYYY = 2012..2025, 14 zips,
  48,207,914 bytes. Each zip holds 36 dekadal maps `cdinx_m_edo_<YYYYMMDD>_t_410_z01.tif`
  plus `README.txt` and `copyright.txt`.
- License: CC BY 4.0. Evidence is the `copyright.txt` shipped in the folder and in every zip
  (its CRC is pinned), plus GDAL metadata items `09_LICENSE` / `10_CITATION_STATEMENT` in every TIFF.
  Attribution: "(c) European Union, Joint Research Centre".

## Scope and homogeneity choices

- **Version**: the folder README documents v4.1.0 for 2012-01-01 .. 2026-06-21 and
  v4.1.1 (fAPAR from NOAA-21 instead of Suomi NPP) from 2026-07-01. Only v4.1.0 is used.
  This is checked through the member names (`_410_`), GDAL `28_PRODUCT_VERSION = 4.1.0`, and
  `source_key` under `ver4-1-0/`.
- **2026 excluded**: the 2026 zip name carries its last dekad (`..._20261201_t.zip`), so its
  URL changes whenever a dekad is added, and half of its content is v4.1.1.
- **One dekad per month (day 11)**: the 504 v4.1.0 dekads of 2012–2025 would take
  1,103,155,200 bytes, above the 1 GB cap. Consecutive dekads are strongly autocorrelated,
  so a fixed monthly dekad is a natural, unbiased subsample.
- **Final files only**: if a dekad had several files, the highest final `zNN` is chosen and
  provisional `pNN` files are never used. In practice every pinned file is `z01`.
- No tiling or cropping beyond removing the 256x256 tile padding at the right and bottom edges.

## Pipeline

- `scripts/probe_zips.py` documents how `sources.tsv` was resolved, using HEAD plus a ranged
  tail GET of each zip's central directory. It is not run by the recipe.
- `download.sh` fetches the 14 zips with `curl -fL -C - --retry ... --speed-limit/--speed-time`
  into `.part` files. Each zip must pass all of these checks before the `.part` is renamed:
  - its pinned size;
  - its exact member set, with each member's CRC32 and sizes;
  - `testzip`;
  - the CC BY text in `copyright.txt`;
  - a full decode plus checksum check of its 12 selected maps.

  The observed sha256 of each zip is logged to `SHA256SUMS.observed`.
- `build.sh` (`scripts/edo_cdi.py build`):
  - re-checks the pins;
  - decodes each map with the table LZW decoder;
  - checks layout, georeference and metadata;
  - checks that the sum equals `32_CHECKSUM_VALUE` (GDAL "sum of abs values");
  - checks the alphabet (0..8), outside share, mode share < 80%, spot checks, an identical
    outside mask and no duplicates;
  - writes `samples/<id>/cdi_class_u8/cdi_<YYYYMMDD>.bin` and `index/<id>/samples.jsonl`.

  Per-map histograms go to `filtered/<id>/build_stats.json`.
- `verify.sh` re-decodes every map with an independent bit-serial LZW decoder, requires byte
  equality with the emitted samples, and re-checks every rule above plus the manifest totals.

During authoring, the full decode was validated on the real 2024 zip: all 36 maps decode, all
36 sums equal the GDAL checksum, the outside-domain mask is identical, and the reference decoder
gives byte-identical output.

## Known caveats

- Low-cardinality class raster (9 symbols, 7 used). 62% of every map is the constant
  outside-domain code 8, at the same cells, so the material is highly compressible. The value-8
  share stays under the 80% fill threshold. Strict v2 may still pair it with other u8 class
  rasters; any such result is to be reported honestly, without remapping.
- The whole-zip sha256 is not pinned, because the zips were not fully fetched while authoring.
  Integrity rests on the pinned zip size, the 532 per-member CRC32 values and sizes, and the
  per-map GDAL checksum.
