# Terra MODIS MOD16A3GF v061 Gap-Filled Annual Total Evapotranspiration (ET_500m) Sinusoidal Tiles (2400x2400), Native UInt16 0.1 kg/m²/yr with Land-Type Fill Codes 65529-65534 (Microsoft Planetary Computer)

- Candidate id: `mpc_modis_mod16a3gf_annual_et_u16`
- Width: uint16
- Quantity: Annual total actual evapotranspiration (0.1 kg/m²/yr, i.e. 0.1 mm/yr; land values ~0-30000) from the Penman-Monteith-based MOD16 algorithm; non-vegetated pixels carry native fill codes 65529-65534 (water, barren, urban, etc.)
- Source: https://planetarycomputer.microsoft.com/dataset/modis-16A3GF-061
- Resources: https://planetarycomputer.microsoft.com/api/stac/v1/collections/modis-16A3GF-061, https://planetarycomputer.microsoft.com/api/stac/v1/search?collections=modis-16A3GF-061, https://modiseuwest.blob.core.windows.net/modis-061-cogs/MOD16A3GF/35/10/2022001/MOD16A3GF.A2022001.h35v10.061.2023029185603_ET_500m.tif, https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs
- License: NASA EOSDIS data use guidance (NASA-mission data CC0 / no restrictions; LP DAAC)
- License evidence: https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance
- License quote: Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0). While there are no restrictions on the use of these data, data users are very strongly urged to cite the data used in their work products.
- Natural record: One MOD16A3GF annual sinusoidal tile ET_500m COG (2400x2400 UInt16, deflate, 512x512 tiles) = one sample
- Estimated samples: 40
- Estimated primary values: 230,400,000
- Estimated download bytes: 360,000,000
- Estimated primary bytes: 460,800,000
- Decode path: STAC search (curl) -> anonymous SAS token -> curl the COG -> classic TIFF IFD (struct) -> zlib.decompress per 512x512 tile (predictor 1) -> crop edge padding to 2400x2400 -> LE uint16. The same decode chain is used by the accepted mpc_modis_mod13a1_ndvi_i16. Validated in the probe on an ET_500m tile.
- Novelty kind: new_quantity
- Measurement type: evapotranspiration_raster
- Instrument line: modis_terra_land_products
- Archive collection: planetarycomputer.microsoft.com/modis
- Novelty evidence: MODIS recipes in the registry: mod13a1 NDVI i16, mod10a1 NDSI u8, mod15a2h FPAR u8, mod21a2 emissivity u8, MOD14 fire mask u8. No evapotranspiration product exists in local or downstream families. --type evapotranspiration_raster has 0 members. The material is a different product and different source files from the NDVI recipe.
- Homogeneity: Terra only (MOD16A3GF; drop the MYD Aqua siblings that share the collection), one year (e.g. 2022, 287 Terra tiles), ET_500m only (not PET/LE/PLE). The fill codes are part of the native product lattice and are kept in place. Select ~40 land-dominant tiles evenly by tile id with an ocean-fill (65534) share cap, e.g. <=30%.
- Risks: Strict v2 collision risk: valid values are a fairly smooth, land-cover-driven field (zlib 1.67 on a coastal Europe tile), which could sit near other 16-bit geo rasters (MODIS NDVI i16, SoilGrids clay). The fill-code block near 65530 is the main distinguishing structure. The license chain is the same as the accepted MOD13A1 recipe; the Earthdata page returns 403 to curl (bot filter), which is not a rights change. The STAC license field reads 'proprietary' with no link.
- Probe evidence: STAC POST search, 2022: 574 items (287 MOD16A3GF Terra). Asset dtype from item_assets: ET_500m uint16, scale 0.1. Downloaded the MYD16A3GF h18v04 2022 ET tile (9.4 MB COG) with an anonymous SAS token: 2400x2400, deflate, 512 tiles, nodata tag 65535. After cropping padding: 9692 distinct values; 65534 27.5%, 65530 2.5%, 65532/65531/65533 <0.3%; valid ET concentrated around 5000-5300 (≈500 mm/yr); zlib 1.67.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_16bit/scout.20261215_230450_050100.jsonl`).
