# Terra MODIS MOD17A2HGF v061 Gap-Filled 8-Day 500 m Gross Primary Productivity (Gpp_500m) over Major Cropland Tiles, Native Int16 on the 0.0001 kg C/m^2 Lattice with MOD17 Land-Cover Fill Codes 32761-32767, One Tile-Composite per Sample (Planetary Computer COGs)

- Candidate id: `mpc_modis_mod17a2hgf_gpp_8day_i16`
- Width: int16
- Quantity: Cumulative 8-day gross primary productivity (light-use-efficiency model on MODIS FPAR plus GMAO meteorology), kg C/m^2 x 1e4. Valid 0..~30000 (probe 0-1152 in a July corn-belt tile). 32761-32767 are product non-vegetated class codes.
- Source: https://planetarycomputer.microsoft.com/api/stac/v1/collections/modis-17A2HGF-061
- Resources: https://planetarycomputer.microsoft.com/api/stac/v1/search?collections=modis-17A2HGF-061, https://modiseuwest.blob.core.windows.net/modis-061-cogs/MOD17A2HGF/11/04/2023201/MOD17A2HGF.A2023201.h11v04.061.2024019120758_Gpp_500m.tif, https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs
- License: NASA EOSDIS open data (CC0 for NASA-led mission data)
- License evidence: https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance
- License quote: Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0). While there are no restrictions on the use of these data, data users are very strongly urged to cite the data used in their work products.
- Natural record: One complete MOD17A2HGF Gpp_500m tile-composite (2400x2400 = 5,760,000 int16) for one tile and one 8-day period. Suggested scope: about 9 cropland tiles (h10v04, h11v04, h11v05, h12v04, h18v03, h19v04, h27v05, h25v06/h26v06, h13v11) x 4 seasonal dates of 2023, Terra only.
- Estimated samples: 36
- Estimated primary values: 207,360,000
- Estimated download bytes: 330,000,000
- Estimated primary bytes: 414,720,000
- Decode path: STAC search for item IDs; download.sh fetches the anonymous PC SAS token and curls each _Gpp_500m.tif (~9 MB). Python stdlib: parse the LE TIFF IFD (512x512 tiles, Deflate, Predictor 1, SampleFormat int16, nodata 32767), zlib.decompress each tile, crop the 2560-padded tile grid to 2400x2400, and write int16 LE. Verified on a real tile.
- Novelty kind: new_quantity
- Measurement type: gross_primary_productivity_raster
- Instrument line: modis_terra_land_products (MOD17 LUE GPP model, gap-filled 8-day)
- Archive collection: planetarycomputer.microsoft.com/modis
- Novelty evidence: No MOD17/GPP recipe exists locally, in staging, in the registry or in the pipeline (grep). --type gross_primary_productivity_raster: 0 families. Nearest is local mpc_modis_mod13a1_ndvi_i16. Same tile and date (h11v04, July 2023): GPP H0 8.58, delta entropy 7.53, 1,112 distinct, zlib 1.73, versus NDVI H0 11.88, delta 10.43, 11,928 distinct, zlib 1.27, so the value distributions differ clearly. The MOD11A2 LST and MOD09A1 State QA candidates in the pipeline are different quantities.
- Homogeneity: One product (MOD17A2HGF v061 Terra), one variable (Gpp_500m), one scale and fill convention. Do not mix in PsnNet, Aqua MYD or the annual NPP. Tile and season variation is within-regime content.
- Risks: (1) Breadth: the fourth 16-bit PC MODIS family (NDVI accepted; LST and State QA in the pipeline), so a judge may call it same-modality content. The stats comparison is the counter-evidence. (2) A Strict v2 clone against other smooth int rasters (esacci biomass u16, soilgrids clay i16, luke biomass) cannot be excluded. Its bimodal structure (small valid values plus ~10-15% fill codes near 32767) is fairly distinctive. (3) High-latitude winter dates are mostly 0, so choose seasons that avoid near-constant samples.
- Probe evidence: The STAC item MOD17A2HGF.A2023201.h11v04 resolves, with Gpp_500m int16 at scale 0.0001. The SAS token was obtained. One full COG fetched (9,227,153 bytes, matching Content-Length): 2400x2400, Deflate, predictor 1, nodata 32767. Decoded: values 0-1152 plus 32766 (556k px) and 32762 (93k px), 1,112 distinct, zlib 1.73. Comparison NDVI tile: MOD13A1 h11v04 2023209.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_16bit/scout.20261221_010635_833286.jsonl`).
