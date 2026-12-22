# ESA WorldCover 2021 Sentinel-1 GAMMA0 median VV uint16 development

## Outcome

Accepted `esa_worldcover_s1_2021_median_vv_gamma0_db_milli_u16`. It holds the VV band of the ESA WorldCover 2021 (v200) Sentinel-1 yearly-median, terrain-flattened GAMMA0 backscatter composite, kept as the provider's native uint16 DN on a 0.001 dB lattice.

This family is distinct from the accepted `sentinel1_grd_measurement_u16` recipe and from the downstream `sentinel1_grd_hh_dn_u16`. Those keep speckled, linear-amplitude single-scene GRD DNs. This recipe keeps a log-domain (dB) per-pixel temporal median produced by a different processor (GAMMA terrain flattening, VITO / WorldCover consortium). Its value lattice is quantized and irregular. It is also distinct from the 8-bit `esa_worldcover_landcover_tiles_u8` class map, which comes from a different bucket and product. Novelty is new content in a known modality (SAR backscatter at 16 bits).

## Source and rights

- Source: AWS Open Data bucket `esa-worldcover-s1` (eu-central-1). Objects are `vvvhratio/2021/<LAT>/ESA_WorldCover_10m_2021_v200_<TILE>_S1VVVHratio.tif`, product_version V2.0.0, creation_time 2022-12-09.
- Access: anonymous HTTPS range GETs with `If-Match` on the pinned S3 ETag. Per tile, the recipe fetches a 131,072-byte header (sha256 pinned) and the contiguous overview-IFD-2 span (offsets and sha256 pinned in `scripts/tiles.tsv`).
- Fetched bytes: 1,463,130,612, i.e. 40 x 131,072 header bytes plus 1,457,887,732 span bytes. That is about 10% of the 268-626 MB objects.
- Licence: CC BY 4.0. The AWS Open Data Registry entry `esa-worldcover-vito-composites.yaml` states `License: "CC-BY 4.0"` for `arn:aws:s3:::esa-worldcover-s1` (`RequesterPays: False`). The GDAL metadata of every tile carries `license: CC-BY 4.0 - https://creativecommons.org/licenses/by/4.0/` and `copyright: ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium`. Citation: doi:10.5281/zenodo.7254221.

## Shape and conversion

Each natural record is one 1x1-degree WorldCover S1 COG tile: 12000x12000 pixels, 3 x uint16 chunky (VV, VH, VH/VV), Deflate, Predictor 2, 1024-pixel tiles. The sample is the VV sample of the file's own internal overview IFD 2 (3000x3000, 1/3000 degree). That overview is a NEAREST stride-4 decimation, so every emitted value is an exact source DN. The full-resolution raster (288 MB of VV per tile) is not tiled or sharded.

Conversion steps: inflate the 9 Deflate tiles, undo TIFF Predictor 2 with stride 3 for sample 0 only (a per-row cumulative sum mod 65536), crop the last tile row and column to 952 pixels (3000 = 2x1024 + 952), and write row-major little-endian uint16. DN 0 is the declared nodata and is kept in place. dB = DN x 0.001 - 45. VH and the ratio are not emitted. Only 2021 v200 is used.

The 40 tiles were chosen by geography to avoid coasts. They span 68N to 45S: subarctic, boreal, temperate, Mediterranean, steppe, desert, high plateau, karst, rainforest, savanna, cerrado, pampas, Patagonia and New Zealand.

## Accepted output

- Primary samples: 40, each 3000 x 3000 = 9,000,000 uint16 values (18,000,000 bytes)
- Primary values: 360,000,000
- Primary bytes: 720,000,000
- Median sample: 9,000,000 values
- Nonzero DN range: 4,977-58,731 (-40.0 to +13.7 dB)
- Distinct values per sample: 8,722 (N64W148) to 17,236 (N24E025)
- Nodata (0) share: at most 0.062 (N55E037, a swath-edge wedge), next 0.011 (N25E110); most tiles under 0.002
- Largest non-nodata value share: at most 0.0029
- Strict v2: STRONG. best_bf 2.121 (top op `zl.range_pack`), gap -0.70%, nearest `silicon_ebsd_detector_u16` (fdist 0.48, d_bf 0.099, c_top3 0.166). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings (values 360,000,000; bytes 720,000,000; 40 samples; median 9,000,000).
- `verify.sh`, run by me: exit 0. Independent decoder B re-derived and byte-compared all 40 samples, and the synthetic self-test passed. build.sh reads only local downloads.
- NEAREST, checked independently: I range-fetched full-res IFD-0 tile 0 of S42W070 (2,689,349 bytes, pinned ETag) and undid the predictor with my own code. All 65,536 of 65,536 IFD-2 pixels equal full-res (4i,4j); other offsets match at most 8%, and a 4x4 mean differs by about 468 codes on average. The builder had probed N48E010. No GDAL tag names the resampling, so the card's "OVR_RESAMPLING_ALG NEAREST" claim was wrong.
- Bytes: median VV per biome is physically plausible (rainforest -6.3 dB, Sahara -15.1 dB, Patagonia -13.1 dB). Last digits are uniform. Neighbour deltas fall on a quantized comb, which is lattice structure of the product and shows no averaging. Tile seams and edge crops match interior statistics. Moscow's nodata is confined to an eastern diagonal wedge.
- Rights: I read the registry YAML and the live page (CC-BY 4.0 for this exact bucket, not requester-pays) and the embedded GDAL licence string. No credentials appear in any script.
- Novelty: `novelty.py --url` crashes on every input (a malformed URL in an existing recipe; tool bug), so I grepped hosts manually and found no overlap. The terms, vocabulary and type checks show only `sentinel1_grd_measurement_u16` at 16 bits for sar_backscatter; downstream `sentinel1_grd_hh_dn_u16` measured d_bf 0.398 and c_top3 0.508.
- Corrections to the builder's summary (not reflected in the recipe files): the minimum distinct count is 8,722, not 10,633, and the maximum nodata share is 6.2% (Moscow), not 1.1%.
