# swisstopo swissALTI3D Lidar-Derived 0.5 m Digital Terrain Model, Alpine 1 km² Tiles, Native Float32 COG

- Candidate id: `swisstopo_swissalti3d_alps_dtm_f32`
- Width: float32
- Quantity: Bare-earth terrain elevation (m, LN02/LHN95 heights in LV95) of the swissALTI3D national DTM, derived from airborne lidar (swissSURFACE3D) ground returns, on a 0.5 m grid. Native float32, not rounded to centimetres.
- Source: https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swissalti3d
- Resources: https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swissalti3d/items?bbox=7.95,46.5,8.0,46.55&limit=5, https://data.geo.admin.ch/ch.swisstopo.swissalti3d/swissalti3d_2019_2639-1149/swissalti3d_2019_2639-1149_0.5_2056_5728.tif, https://data.geo.admin.ch/ch.swisstopo.swissalti3d/swissalti3d_2019_2639-1150/swissalti3d_2019_2639-1150_0.5_2056_5728.tif
- License: LicenseRef-swisstopo-OGD-BY
- License evidence: https://www.swisstopo.admin.ch/en/terms-of-use-free-geodata-and-geoservices
- License quote: The free geodata and geoservices of swisstopo may be used, distributed and made accessible. Furthermore, they may be enriched and processed and also used commercially. A reference to the source is mandatory. (Same terms already accepted for swisstopo_swisssurface3d_alps_las_z_i32; the STAC license='proprietary' is the generic placeholder.)
- Natural record: One complete 1 km x 1 km swissALTI3D 0.5 m tile: the 2000x2000 float32 full-resolution IFD of the COG, ignoring overviews. Suggested: about 25 pinned high-relief alpine tiles spread over several massifs (Bernese Oberland, Valais, Graubünden). Avoid border tiles with -9999 nodata and large lakes.
- Estimated samples: 25
- Estimated primary values: 100,000,000
- Estimated download bytes: 405,000,000
- Estimated primary bytes: 400,000,000
- Decode path: curl the pinned COG (16.1 MB each; one-byte range GET returned 206). Parse the first TIFF IFD in pure Python: 2000x2000, 32-bit float (339=3), LZW (259=5), no predictor (317=1), 128x128 tiles. A stdlib LZW decoder plus tile assembly was validated in /tmp/autocollect/scripts/tiflzw.py on a 2 m tile. Overviews (next IFD at 1212) are ignored. Keep -9999 nodata in place if present, but select tiles that have none.
- Novelty kind: new_content_same_modality
- Measurement type: dem_elevation_raster
- Instrument line: swisstopo airborne lidar (swissSURFACE3D) ground returns gridded to swissALTI3D DTM
- Archive collection: swisstopo_data_geo_admin_stac
- Novelty evidence: dem_elevation_raster has only 16-bit members (nasa_pds_mola_megdr_i16, skadi_srtm_hgt), so no local 32-bit DEM raster exists. Downstream 32-bit has only point-sampled geonames_dem_i32 and tabular_elevation_f32. novelty.py --url .../ch.swisstopo.swissalti3d/: same host only, 1 recipe (swisstopo_swisssurface3d_alps_las_z_i32, the raw LAS point Z int32 codes of the classified point cloud, a different product with a different quantity lattice and layout). Elevation term matches are station/point catalogs only. Honest label: same physical modality as the 16-bit DEMs, but a different source, precision regime (float sub-cm mantissa noise at 0.5 m posting) and width.
- Homogeneity: One product (swissALTI3D, 2019 release tiles), one grid (0.5 m, LV95 EPSG:2056), one unit (m), one storage format. Restricting to alpine high-relief tiles keeps the terrain regime coherent.
- Risks: (1) This is the same modality as the existing 16-bit DEMs. The user priority favours new modalities, so it ranks below the other two cards. (2) Smooth float32 rasters have been rejected as compression-equivalent to unrelated families (ITS_LIVE vs yearpredictionmsd, HMI vs WMAP), so zlsim WEAK is a real possibility. (3) Pure-Python LZW on 16 MB tiles is slow (seconds per tile) but bounded. (4) Tile edges and lakes can introduce -9999 or flat runs, so tile selection must check this.
- Probe evidence: STAC items API live. The 0.5 m asset swissalti3d_2019_2639-1149_0.5_2056_5728.tif has content-length 16,128,970. Its 64 KB header shows 2000x2000, float32, LZW, predictor 1, 128x128 tiles, overview IFD present. A full decode of the 2 m tile swissalti3d_2019_2485-1109_2_2056_5728.tif (177 KB, border tile) gave 34,848 valid values 332.59-401.35 m, 31,836 distinct, 0.2% on a cm lattice (genuine float), min gaps 3.1e-05.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_32bit/scout.20261129_222338_455498.jsonl`).
