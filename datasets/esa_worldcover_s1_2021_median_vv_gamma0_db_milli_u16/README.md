# ESA WorldCover 2021 v200 Sentinel-1 median GAMMA0 composite: VV backscatter (0.001 dB, uint16)

**Material.** The VV band of the ESA WorldCover Sentinel-1 yearly median
gamma0 backscatter composite for 2021 (product version V2.0.0), produced by
VITO and the WorldCover consortium from Sentinel-1 GRD data with GAMMA
software. It is published as one Cloud-Optimized GeoTIFF per 1x1-degree tile
in the public AWS bucket `esa-worldcover-s1`
(`vvvhratio/2021/<LAT>/ESA_WorldCover_10m_2021_v200_<TILE>_S1VVVHratio.tif`).
Each file has 3 x uint16 chunky pixels: VV, VH, VH/VV. All use
`dB = DN x 0.001 - 45`, and nodata is 0. The embedded metadata says "Data is
dB scaled". The AWS registry text calls the composite "power scaled", but the
GDAL scale/offset and the value range (VV DN ~20,000-57,000, i.e. about
-25..+12 dB) show the stored values are dB.

**Sample = natural record.** There is one sample per tile. It is the VV
sample of the file's own internal overview IFD 2: 3000 x 3000 pixels at
1/3000 degree, 9,000,000 uint16 values, 18 MB. GDAL wrote that overview with
NEAREST decimation. A probe on N48E010 matched IFD-2 pixel (i, j) to
full-resolution pixel (4i, 4j) for all 65,536 compared pixels, so the values
are exact source DNs, decimated 4x. The full-resolution raster
(12000 x 12000, 288 MB of VV per tile) is deliberately not tiled or sharded.
Using the published overview keeps 40 tiles of geographic diversity under the
1 GB cap, and it fetches about 10% of each object.

**Scope.** 40 land-dominated tiles (`scripts/tiles.tsv`) were chosen by
geography before any pixel was inspected. They run from 68N to 45S across
every inhabited continent and cover tropical rainforest, savanna, cerrado,
farmland, steppe, desert, high plateau, mountains, boreal forest and
subarctic terrain. Coastal tiles were avoided. Only 2021 v200 is used; the
2020 v100 files come from a different processing version and are never
mixed in. VH and the ratio are not emitted.

**Output.** 40 samples x 18,000,000 bytes = 720,000,000 bytes of primary
output, written to
`$DATA_DIR/samples/<id>/esa_worldcover_s1_2021_vv_gamma0_db_milli_ifd2_u16/<TILE>_vv_ifd2_3000x3000.u16le.bin`,
plus `$DATA_DIR/index/<id>/samples.jsonl`. Index rows carry the tile, region,
upper-left corner, source URL/ETag, span sha256, sample sha256, zero count,
distinct count, top-value share and min/max.

## Scripts

- `download.sh`: for each tile, sends two anonymous range GETs, each with
  `If-Match: <pinned ETag>`. The first fetches bytes 0-131071, which hold all
  five IFDs; its sha256 is pinned. The second fetches the contiguous IFD-2
  span, from the first tile's GDAL size leader through the last tile's
  trailer. Its offsets are pinned and re-derived from the header. The span
  resumes by appending its missing tail. The script also fetches the AWS
  registry YAML as licence evidence. `scripts/wcs1.py check-downloads` then
  validates:
  - the TIFF structure, georeferencing and GDAL metadata (VV band, scale,
    offset, nodata, product tile/version, 2021 time range, CC-BY licence)
  - every block leader/trailer
  - every tile inflating to exactly 6 MiB
  - a decoded centre tile

  It records each span's sha256 in `download_check.json`. Expected download:
  1,463,130,612 bytes.
- `build.sh`: runs the synthetic self-test, then decoder A
  (`scripts/wcs1.py build`). Decoder A inflates the tiles and undoes
  Predictor 2 with stride 3 for sample 0 only (a per-row cumulative sum mod
  65536). It then crops the edge tiles (3000 = 2x1024 + 952), writes the
  samples and index, and checks the manifest totals.
- `verify.sh`: runs the self-test, then decoder B (`scripts/wcs1.py verify`).
  Decoder B has a separate minimal TIFF tag reader, streaming inflate and an
  explicit per-pixel predictor loop. It byte-compares every sample and
  re-checks the span/sample hashes, the value policy and the index fields.
- `scripts/selftest_wcs1.py`: builds a synthetic 300 x 300, 3-sample,
  Deflate + Predictor-2 COG-like TIFF with 128-pixel tiles, edge crop, values
  that force wraparound, and VH/ratio planes that differ from VV. Both
  decoders must reproduce VV exactly, and corrupted leaders/trailers must be
  rejected.
- `discover.sh`: documentation only. It re-derives the `tiles.tsv` columns
  from HEAD and header range requests.

## Value policy

DN 0 (nodata) is kept in place as an explicit sentinel. Build and verify both
fail a sample if any of these holds:

- zeros exceed 20%
- any single value covers 80% or more
- it has fewer than 200 distinct values
- it is constant or duplicated

## Licence

CC BY 4.0. The licence string is in every file's GDAL metadata ("CC-BY 4.0 -
https://creativecommons.org/licenses/by/4.0/"), and the AWS Open Data
Registry entry gives `License: "CC-BY 4.0"` for a bucket that is not requester-billed.
Attribution: "ESA WorldCover project 2021 / Contains modified Copernicus
Sentinel data (2021) processed by ESA WorldCover consortium"; cite
https://doi.org/10.5281/zenodo.7254221.

## Novelty and caveats

- Nearest local relatives:
  - `sentinel1_grd_measurement_u16`: raw linear-amplitude, speckled
    single-scene GRD DNs.
  - `earthbigdata_s1_global_coherence_vv_coh12_u8`: 8-bit coherence.
  - `esa_worldcover_landcover_tiles_u8`: the 8-bit class map from a
    different bucket.
  - Downstream: `sentinel1_grd_hh_dn_u16`.

  This recipe is a log-domain (dB, 0.001 lattice, offset -45) yearly-median
  composite. It has the same satellite, but a different product, processor
  and value regime.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, 2026-12-21): verdict
  STRONG, no redundant series. Candidate best_bf 2.121 (top op
  `zl.range_pack`), gap -0.70%. Nearest neighbour by features:
  `silicon_ebsd_detector_u16` (fdist 0.48, d_bf 0.099, c_top3 0.166).
  Named relatives, which are not among the 10 feature-nearest (fdist > 0.67):
  - `sentinel1_grd_hh_dn_u16` (TR training): d_bf 0.398, c_top3 0.508.
  - `esacci_biomass_v6_agb_100m_tiles_u16` (local library profile):
    d_bf 0.000 (best_bf 2.1213 vs 2.1212), c_top3 0.114. Codec-level
    ratios are close, but the families are separated by feature distance.
  - `esacci_biomass_v6_agb_2020_100m_mg_per_ha_u16` (TR OOD): d_bf 0.584,
    c_top3 0.584.
  The local `sentinel1_grd_measurement_u16` library entries have no codec
  profile, so they could not be compared directly.
- The emitted raster is the provider's published overview, not the
  full-resolution grid, and the manifest says so.
- Integrity pins in `tiles.tsv`: object size, ETag, header sha256, IFD-2
  span offsets and (since the first download) the span sha256 of all 40
  tiles.
