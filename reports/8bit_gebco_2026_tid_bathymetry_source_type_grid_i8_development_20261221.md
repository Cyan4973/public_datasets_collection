# GEBCO_2026 Type Identifier (TID) int8 development

## Outcome

Accepted `gebco_2026_tid_bathymetry_source_type_grid_i8`, which collects the GEBCO_2026 Grid Type Identifier raster as native signed 8-bit codes.

For each 15-arc-second cell of the global GEBCO terrain model, the TID gives the code of the data type behind that cell's depth or elevation:
- 0: land
- 10-17: direct measurements (singlebeam, multibeam, seismic, isolated sounding, ENC sounding, lidar, optical, combined)
- 40-48: indirect sources (satellite-gravity prediction, interpolation, chart and ENC contours, gravity-guided soundings, airborne gravity, grounded iceberg, Argo float, animal-borne loggers)
- 70-72: pre-generated grid, unknown source, steering points
- 127: nodata

The corpus already has bathymetry, but only as depths: BlueTopo elevation f32 and EM300/EM304 soundings. It also has categorical 8-bit geo rasters (WorldCover, HydroSHEDS D8, geomorphons, cloud-type codes). It has no data-provenance raster, and nothing from GEBCO. The novelty is a new quantity from a new source, not a new modality.

## Source and rights

- Source: CEDA archive copy of the BODC-held GEBCO_2026 release, `https://dap.ceda.ac.uk/bodc/gebco/global/gebco_2026/type_identifier_grid/geotiff/gebco_2026_tid_geotiff.zip`
- Compressed bytes: 96,150,976 (10 members: 8 TID tiles plus 2 PDFs)
- SHA-256: `90720c74c0702fd8763d8eb8a23b1c0c6c024c38fef93742bbccafddba2f307d`
- Member sizes and CRC32 values are pinned for all 10 members.
- Catalogue: CEDA record `fb236c93aa574cb9b5154db45dfdd784`, DOI 10.5285/4f68d5c7-45eb-f999-e063-7086abc036fa
- Licence:
  - The GEBCO terms of use, shipped in the zip, place "The GEBCO Grid and other GEBCO-derived information products" in the public domain. Users may copy, adapt and use them commercially, must give attribution, and must not imply endorsement. The grid is not for navigation.
  - The CEDA catalogue gives OGL v3 and says "Public data: access to these data is available to both registered and non-registered users".
  - Each TIFF's `NC_GLOBAL#license` repeats the public-domain statement.

## Shape and conversion

GEBCO issues the TID only as one global grid or as eight 90°×90° GeoTIFF tiles of 21600×21600 cells. Each sample is one complete tile.

Each tile is a classic little-endian TIFF: uncompressed, SampleFormat 2, 8-bit, one band, 21600 one-row strips, GDAL_NODATA '127'. The build:
- inflates the zip member and parses the IFD;
- writes each strip at its row position, rows north to south and cells west to east;
- crops, remaps and reorders nothing; nodata 127 is kept in place.

The allowed code set {0,10-17,40-48,70-72,127} is the TIFF's own `tid#flag_values` plus `_FillValue`.

Tile choice is a fixed rule: the two members with the largest deflated size, i.e. the most heterogeneous tiles. A third 466.56 MB tile would exceed the 1 GB cap, and natural records are not split.

## Accepted output

- Primary series: `gebco_2026_tid_cell_code_i8` (int8, native_numeric)
- Primary samples: 2
- Primary values / bytes: 933,120,000 / 933,120,000

Tile `n90.0_s0.0_w-90.0_e0.0`:
- 466,560,000 cells, 18 distinct codes
- Dominant code 0 (land) at 29.52%; then 40 at 27.68% and 11 at 22.48%
- No nodata cells
- SHA-256 `601bcea7ab700ffe5732d150a1429139b9e80865c82ce9a13d2b252a6b864369`

Tile `n0.0_s-90.0_w90.0_e180.0`:
- 466,560,000 cells, 18 distinct codes
- Dominant code 40 at 28.86%; then 70 at 24.73% and 11 at 16.83%
- No nodata cells
- SHA-256 `38ef99d795d41211c5a7458c53efea0780fcb0827094733b6d12429d7bc47bf0`

Strict v2 verdict is STRONG:
- best_bf 41.11, top op `zl.delta_int`, transformer gap 0.5%
- Nearest family: `tr_ood:maine_topobathy_classification_u8` at fdist 0.408 (d_bf 1.86, c_top3 2.03, not a clone)
- No redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` passes with no warnings: 933,120,000 primary values, 2 samples, width 8.
- **Verify:** I re-ran `verify.sh` and it succeeded. The verifier is independent of the builder (struct zip walk, raw inflate, its own IFD parser, GeoTIFF tie-point and pixel-scale check). It compared every strip byte for byte and re-checked histograms, sha256 and manifest totals. build.sh and verify.sh read only the local pinned zip; neither makes a network call.
- **Bytes:** I spot-checked cells with stdlib Python. They put land (0) at Greenland, Florida, the Sahara, Iceland, central Australia, New Zealand and Java. Deep ocean is 40, Antarctica's interior is 70, and Hudson Bay shows ship-track codes 10/11/17. Orientation is correct.
  - Rows are nearly all distinct: 21,581 and 21,599 of 21,600. Only 20 and 2 rows are constant, all at the poles.
  - Mean run length is 31 and 40 cells, and zlib-6 compresses 30.8x and 32.8x: run-heavy, not degenerate.
- **Code set:** I parsed the TIFF GDAL metadata. `flag_values` includes the 2026 codes 47 and 48, `_FillValue` is 127, and `valid_range` is {-128,127}. The int8 width is native.
- **Rights:** I read the terms-of-use PDF from the pinned zip, the CEDA licence README, and the CEDA catalogue record (public access, OGL v3, TID listed as a variable).
- **Novelty:** `novelty.py --url` crashes on a bracketed URL in an existing recipe (a tool bug), so I grepped by hand. GEBCO appears in no accepted recipe or registry row; the only pipeline/candidates.tsv match is this candidate's own ledger row. `--terms` finds no matches in the registry or downstream. `--type`, `--instrument` and `--archive` each return 0.
- **Sample count:** only 2 samples, but the cap allows no more for 466.56 MB natural tiles, and there is accepted precedent (`nasa_pds_themis_ir_mosaic_u8`, 2 samples, 949 MB).
- **Categorical codes:** precedent covers them (HydroSHEDS D8, MRMS PrecipFlag, NSRDB cloud type, IGSR mask codes).
