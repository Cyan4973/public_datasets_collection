# FMI Korpo 0.5° PPI hydrometeor classification uint8 development

## Outcome

Accepted `fmi_radar_ppi_hclass_u8`. It holds 99 native uint8 dual-polarization hydrometeor-class rasters from the lowest (0.5°) quality-controlled PPI of the Finnish Meteorological Institute's Korpo (`fikor`) C-band radar.

This is the corpus's first weather-radar hydrometeor-classification family at any width. The same radar already supplies `fmi_radar_ppi_vrad_u8`, but that recipe is Doppler radial velocity from a different product file (`_vrad_qc.tif`), and its scan hours (00/06/12/18 UTC) are disjoint from this recipe's 03/09/15/21 UTC. The nearest conceptual neighbours are the categorical rasters `sentinel2_l2a_scene_classification_u8`, `noaa_ims_snow_ice_cover_u8` and `esa_worldcover_landcover_tiles_u8`, plus the queued `noaa_mrms_conus_precipflag_codes_u8` draft. Strict v2 measured STRONG: the nearest family is `tr_ood:openimages_bbox_flags_i8` at fdist 0.6825, with no redundant, sibling, fill or interleave flags.

## Source and rights

- Source: FMI public AWS Open Data bucket `fmi-opendata-radar-geotiff` (eu-west-1), anonymous HTTPS, not requester-pays.
- Objects: 99 keys `<YYYY>/<MM>/<DD>/fikor/<YYYYMMDDHH>00_fikor_ppi_0.5_hclass_qc.tif`, each pinned in `sources.tsv` by S3 versionId, size and single-part ETag MD5.
- Download: 11,355,976 bytes (67–201 KB per file).
- License: CC BY 4.0. FMI's "Radar data on AWS S3" page says "The data is licensed by the Creative Commons Attribution 4.0 International license (CC BY 4.0)" and names the GeoTIFF bucket. The same page documents the hclass conversion "0=no signal, 1=non met, 2=rain, 3=wet snow, 4=dry snow, 5=graupel, 6=hail". Attribute FMI.

## Shape and conversion

- Natural record: one PPI scan product file, i.e. one 2003 × 2003 band-1 raster with 250 m pixels on EPSG:3067 (TM35FIN), a 500 km square centred on the radar.
- Codes:
  - 0 is no signal inside coverage.
  - 2–6 are rain, wet snow, dry snow, graupel and hail.
  - 1 (non-meteorological) is allowed but never occurs, apparently because QC removes it.
  - 255 is the declared GDAL NoData, the corners outside the 250 km disc.
- Conversion: a pure-stdlib classic-TIFF IFD parse and TIFF-LZW decode (MSB-first, Clear 256 / EOI 257, early change, 9–12 bit) of 16 tiles of 512 × 512, placed row-major and cropped to 2003 × 2003. Codes are written unchanged, with no predictor or remap.
- Per-file assertions:
  - GDAL metadata exactly IMAGETYPE / TITLE / UNITS=HCLASS, with no SCALE or OFFSET
  - NoData '255'
  - Software `Rack_fmi.fi 10.7`
  - description `COMP:HCLASS:PPI:elangles(0.5)`
  - DateTime equal to the key timestamp
  - pinned pixel scale, tiepoint and EPSG:3067
  - every code in {0..6, 255}
  - NoData fraction 0.20–0.30, meteorological fraction ≥ 0.01, at least 2 meteorological classes
  - no near-identical rows and no duplicate raster
- Homogeneity: one site, elevation, product and QC flavour, one code table and grid, and one processing-software version. Excluded:
  - the Rack 8.3.2 era (≤ 2025-02)
  - the Rack 16.4 era (from 2026-03-23, plus sporadic files such as 2026-01-02 03:00), which uses a different description and adds OFFSET/SCALE; 8 such candidates were rejected during discovery
  - the other FMI radars and elevations
- Selection (`discover.sh`, metadata only):
  1. HEAD every 03/09/15/21 UTC scan from 2025-03-01 to 2026-03-31 (1,554 of 1,584 exist) and keep the largest file per day.
  2. Per month, take the eight largest of at least 65,000 bytes that pass the header check, never on the same or an adjacent day as an already chosen scan.

## Accepted output

- Primary samples: 99
- Primary values / bytes: 397,188,891
- Sample size: 4,012,009 values each (min = median = max)
- Months covered: 13 (2025-03..2026-03). Eight scans per month, except 7 in 2026-01 and 6 each in 2026-02 and 2026-03.
- Hours: 03 UTC ×28, 09 ×28, 15 ×24, 21 ×19
- Code totals: 0 = 224,441,034 (56.5%); 2 rain = 14,373,499 (3.6%); 3 wet snow = 16,708,276 (4.2%); 4 dry snow = 55,551,313 (13.8%); 5 graupel = 436,776 (0.11%); 6 hail = 9,531 (0.002%); 255 = 85,668,462 (21.57%); 1 = 0
- NoData: exactly 865,338 pixels per scan, with an identical mask in every scan
- Meteorological fraction per scan: 2.97%–53.5%, median 19.9%
- Graupel occurs in 90 scans and hail in 51 by raw pixel counts. The README's "74 and 21" counts only scans where the class fraction is still non-zero after rounding to 5 decimals, i.e. about 20 or more pixels.
- Aggregate SHA-256 of per-sample SHA-256s: `ceae097f566c7a52706e2bceaa82faf79e8854b056b02281a587e42e3491e2f1`

Caveats (documented in the README):
- The material is categorical and very low-cardinality, with 7 symbols effectively in use, and highly compressible: xz brings a 4 MB raster down to 38–74 KB.
- Selecting by file size biases toward widespread precipitation. Winter picks are almost purely dry snow.
- The product is FMI's operational Cartesian resampling of polar gates.

## Judge checks

- `python3 tools/autocollect/gate.py staging/fmi_radar_ppi_hclass_u8`: PASS, no warnings.
- `bash staging/fmi_radar_ppi_hclass_u8/verify.sh`, run by me: selftest_ok, then verify_ok for 99 samples, 397,188,891 bytes, 13 months. Every sample was re-decoded from its source and compared byte-for-byte.
- build.sh and verify.sh read only `.data/` files, and contain no network calls. discover.sh and download.sh use only anonymous curl HEAD, range and GET requests by versionId. No credentials appear in any script or in `sources.tsv`.
- Driver download log: 99/99 files, 11,355,976 bytes, each passing size, MD5 and the full-decode product check. The build log aggregate equals the SHA-256 above.
- Independent decode: my own IFD parser and differently structured TIFF-LZW decoder (dictionary table, big-integer bit reader) reproduced samples 202503050300, 202507302100 and 202601130900 exactly. TIFF tags match the claims.
- Byte inspection with stdlib Python:
  - All 99 index histograms show codes only in {0, 2..6, 255}.
  - NoData is exactly 865,338 pixels in every scan, and the subsampled mask is identical across all 99.
  - The monthly met-class mix shifts with the seasons: July 2025 is rain 32% / wet snow 35% / dry snow 31%, January 2026 is 100% dry snow.
  - An ASCII thumbnail of 2025-07-30 21:00 shows the coverage disc with coherent rain and wet-snow cells and dry snow at long range.
  - There is no strict 2×2 pixel replication: both column-pair alignments agree about 97% of the time, which is smoothness, not upsampling.
  - Met-mask Jaccard between consecutive scans is 0.002–0.53 (median 0.19), so there are no near-duplicates.
- Rights: I fetched the FMI page myself and confirmed the CC BY 4.0 statement covers the `fmi-opendata-radar-geotiff` bucket, along with the documented hclass code table.
- Novelty:
  - `novelty.py --url fmi-opendata-radar-geotiff --terms hclass hydrometeor graupel precipflag` found only the Parsivel DSD recipe (the word "hydrometeor"), this draft and the queued MRMS PrecipFlag draft, and nothing downstream.
  - `--type weather_radar_hydrometeor_classification` returned 0 matches. The same instrument line and archive appear only in `fmi_radar_ppi_vrad_u8`, which is a different quantity and product file with disjoint scan times.
- Precedent for categorical native class rasters as uint8 primary payload: `sentinel2_l2a_scene_classification_u8`, `noaa_ims_snow_ice_cover_u8`, `mpc_usda_cdl_confidence_u8`.
