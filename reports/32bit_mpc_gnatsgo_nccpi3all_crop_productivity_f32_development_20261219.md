# gNATSGO NCCPI v3 (all crops) float32 development

## Outcome

Accepted `mpc_gnatsgo_nccpi3all_crop_productivity_f32`: the USDA-NRCS gNATSGO National Commodity Crop Productivity Index v3, all crops (`nccpi3all`), as native float32 rasters over the conterminous US.

This is the first soil-survey map-unit interpretation raster in the corpus. The values are a dimensionless crop productivity rating, assigned per SSURGO/STATSGO2/RSS map unit and rasterized, so each tile is a mosaic of constant-valued polygons on a 0.001 value lattice. The nearest local soil families are different quantities and generation processes:
- `isric_soilgrids_clay_i16`: smooth ML-predicted 16-bit values;
- `esacci_sm_combined_daily_soil_moisture_f32`: microwave volumetric soil moisture;
- AfSIS MIR spectra and COSMOS-UK TDT probes.

## Source and rights

- Source: Microsoft Planetary Computer STAC collection `gnatsgo-rasters` (gNATSGO July 2020 release), asset `nccpi3all`, blobs under `https://soils.blob.core.windows.net/gnatsgo/july2020/tiles/`.
- Licence: CC0-1.0, declared in the STAC collection record. USDA-NRCS is listed as licensor, producer, processor and host, and Microsoft as processor and host. The data are a US federal work.
- Access: an anonymous, short-lived SAS from `/api/sas/v1/token/soils/gnatsgo`, fetched on each run and never stored. This is the same pattern as the accepted `modis_active_fire_mask_u8` and `mpc_aster_l1t_tir_u16` recipes.
- Download: 48 pinned items. Per item it fetches two range GETs: a 64 KB header (sha256 pinned) and the contiguous span of the 16 IFD-3 Deflate tiles.
  - Total: 3,145,728 header bytes + 63,646,179 span bytes = 66,791,907 bytes.
  - That is about 4.6% of the 1,444,370,607 bytes the full COGs weigh.

## Shape and conversion

- Natural record: one gNATSGO CONUS tile, a 163.84 km square in NAD83 CONUS Albers.
  - Full resolution (IFD 0) is 16384x16384 at 10 m, 1.07 GB per tile: one record alone exceeds the 1 GB cap.
  - Each sample is therefore the tile COG's own published overview IFD 3: NewSubfileType 1, 2048x2048 at 80 m.
- Conversion:
  - check the IFD-3 tags: Compression 8, Predictor 1, SampleFormat 3, BitsPerSample 32, 512x512 tiles, GDAL_NODATA -9999;
  - inflate the 16 tiles and stitch them row-major, north row first;
  - write the float32 values unchanged, little-endian.
- No rescaling, resampling, reprojection or nodata remapping. -9999 stays in place.
- Selection: the 348 full-size CONUS items carrying `nccpi3all`, sorted north to south then west to east. For k = 0..47 the selector starts at index floor(k*348/48) and takes the first unused tile whose IFD 5 has nodata ≤ 0.40 and is fully on the lattice. 82 tiles were probed and 48 kept.

## Accepted output

- Samples: 48 (one per tile), each 2048x2048 float32 = 16,777,216 bytes.
- Primary values: 201,326,592. Primary bytes: 805,306,368.
- Valid values: 176,328,906. Nodata (-9999): 24,997,686 (12.42%).
- Per-sample fill: 0.0092–0.3974, mean 0.1242.
- Distinct valid values per sample: 122–742.
- Valid range overall: 0.000–0.991.
  - Per-sample maxima: 0.170 (arid West) to 0.991 (Corn Belt/East).
- Largest single-value share: 0.145.
- Vertical-neighbour equality: 0.46–0.95.
- Off-lattice pixels: 0.
- Strict v2 breadth: STRONG.
  - Nearest family: `nd:cms_genWeight` at fdist 0.400.
  - best_bf 38.97, top op `zl.sparse_num`, gap_pct -2.6.
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings (median 4,194,304 values, width 32).
- **Verify:** I ran `verify.sh` myself: `verify_ok samples=48 bytes=805306368`.
  - `scripts/verify_samples.py` shares no code with the build: it has its own IFD walker and uses `zlib.decompressobj` and memoryview assembly.
  - It byte-matched all 48 samples and recomputed the lattice, fill, degeneracy, index statistics and manifest totals.
- **Build locality:** `build.sh` reads only the local `.hdr`/`.ifd3` files and the receipts, and refuses a plan that differs from the downloaded copy.
- **Bytes:** I inspected 7 samples spread across the plan with `array`/`struct`.
  - All valid values are finite and in [0,1], and every distinct value is 0.001-lattice exact.
  - -9999 is the only sentinel. 0.0 is a real low rating at 0.022% of pixels, not a pseudo-fill.
  - Float exponents span 117–126, so these are genuine float32 bit patterns, not widened integers.
  - Mean horizontal runs are 2.3–12.9 pixels, consistent with a polygon mosaic.
  - The 48 bboxes are distinct, grid-aligned and non-overlapping, and span 24 columns x 16 rows of the CONUS grid.
- **Overview fidelity:**
  - I dumped the TIFF tags of one header. There are 6 IFDs; IFD 0 is 16384x16384 with GDAL metadata naming the nccpi3all band.
  - I range-fetched one full-resolution IFD-0 tile (19,708 bytes, HTTP 206). IFD3[i][j] == IFD0[8i][8j] held for 4096/4096 pixels.
  - So the overview is an exact stride-8 decimation of the native values, not an averaged or mode resample.
- **Rights:** I opened `stac/collection.json`: `license` = CC0-1.0, with the USDA-NRCS licensor and the `nccpi3all` asset description present.
  - A grep for `sig=` over the logs, downloads and recipe found only the SAS validation code, so no token is stored.
- **Novelty:** I ran `novelty.py` through a `/tmp` wrapper, because the tool crashes on a malformed bracketed URL in some existing recipe.
  - The URL and the terms gnatsgo, nccpi, ssurgo and statsgo match nothing outside this candidate.
  - Breadth-key queries return 0 matches for each key.
- **Caveats noted, not blocking:**
  - 805 MB is well above the ~100 MB downstream sampling scale, but it is under the cap and in line with accepted large raster families.
  - The values could be stored as u16 x1000, but float32 is the upstream dtype and is preserved, not widened.
  - Accepted COG recipes so far have used IFD 0. Using an overview here is justified because a single full-resolution record exceeds the cap, and the overview's values were verified to be native.
