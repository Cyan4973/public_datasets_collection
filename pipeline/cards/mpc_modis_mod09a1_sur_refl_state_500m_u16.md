# Terra MODIS MOD09A1 v061 8-Day 500 m Surface Reflectance State QA Bitfield (sur_refl_state_500m: cloud state, cloud shadow, land/water class, aerosol quantity, cirrus, internal cloud/fire/snow, MOD35 snow, adjacency, BRDF flags) over Land Tiles, One Tile-Composite per Sample, Native UInt16 (Planetary Computer COGs)

- Candidate id: `mpc_modis_mod09a1_sur_refl_state_500m_u16`
- Width: uint16
- Quantity: Per-pixel 16-bit packed surface-reflectance state QA word (bit-packed categorical flags; the high byte carries cirrus, internal-cloud, fire, snow, adjacency and BRDF bits)
- Source: https://planetarycomputer.microsoft.com/api/stac/v1/collections/modis-09A1-061
- Resources: https://planetarycomputer.microsoft.com/api/stac/v1/search?collections=modis-09A1-061, https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs, https://modiseuwest.blob.core.windows.net/modis-061-cogs/MYD09A1/10/05/2024193/MYD09A1.A2024193.h10v05.061.2024202044058_sur_refl_state_500m.tif
- License: CC0 (NASA Earthdata data use guidance; no product-specific restriction)
- License evidence: https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance
- License quote: Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0). While there are no restrictions on the use of these data, data users are very strongly urged to cite the data used in their work products.
- Natural record: One MOD09A1 granule's full sur_refl_state_500m band (2400x2400 = 5,760,000 pixels, one sinusoidal tile x one 8-day composite)
- Estimated samples: 76
- Estimated primary values: 437,760,000
- Estimated download bytes: 250,000,000
- Estimated primary bytes: 875,520,000
- Decode path: STAC search (anonymous) for MOD09A1 (Terra only) items over a fixed list of ~19 land h/v tiles x 4 seasonal composites in one year. Fetch the anonymous SAS token for modiseuwest/modis-061-cogs (same mechanism as the accepted mpc_modis_mod13a1_ndvi_i16 recipe) and curl the COGs. Pure-Python TIFF parse: little-endian, 2400x2400, bps 16, compression 8 (Deflate), predictor 1, 512x512 tiles (25 tiles, TileOffsets/ByteCounts tags), zlib.decompress per tile, reassemble rows, write LE uint16. Verified on two tiles of a real granule.
- Novelty kind: new_quantity
- Measurement type: surface_reflectance_qa_bitfield_raster
- Instrument line: terra_modis_mod09a1_c061_sur_refl_state_500m
- Archive collection: planetarycomputer.microsoft.com (modis-09A1-061, modiseuwest modis-061-cogs)
- Novelty evidence: novelty.py --terms sur_refl_state MOD09A1: no recipe/registry/ledger/downstream match. No MOD09/MYD09 collection in the registry. No 16-bit QA/bitfield raster family exists; the closest are the u8 MOD10A2 snow chronology bitfield and u8 cloud/precip class codes. novelty.py --type surface_reflectance_qa_bitfield_raster: 0 same-type, 0 same-archive. MPC MODIS products already used (13A1 NDVI, 11A2 LST, 16A3 ET, 10A1/10A2, 14A2, 15A2H, 21A2) are separate products and granules, not this file.
- Homogeneity: One platform (Terra MOD09A1 only, no Aqua MYD09A1 mixing), one collection (061), one band, one bit layout, land tiles only. A single regime: packed QA word on the 500 m sinusoidal grid. Seasonal spread varies the flag mix within one coherent process.
- Risks: Strict v2: a highly compressible low-cardinality 16-bit raster could sit near other categorical rasters (e.g. usgs_gap_landfire class i16, echotop codes). The bit-packed code structure (values like 72, 136, 8264, 8328, 1032) is distinctive. Bitfield QA could be called flag metadata, but the user priorities explicitly ask for mask/quality/flag/status regimes at 16 bits. The SAS token expires (about 1 day), so download.sh must refresh it, as the existing recipe does. Ocean tiles are near-constant and must be excluded. Per-file size varies (1-5 MB).
- Probe evidence: HEAD with SAS: HTTP 200, Content-Length 1,764,236 (MYD09A1 h35v10 state file). Header range probe: W=H=2400, bps 16, comp 8, predictor 1, 512x512 tiles, 25 tile offsets. Decoded 2 tiles of MYD09A1.A2024193.h10v05 (US land): tile 6 has 38 distinct values, top 72/136/80/200, 0.47% >255, zlib ratio 18.6. Tile 12 has 102 distinct values, top 72/136/8328/80/8264/8332/1032, 31% >255, zlib ratio 6.2. STAC lists modis-09A1-061 with asset sur_refl_state_500m (uint16).

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_091422_751263.jsonl`).
