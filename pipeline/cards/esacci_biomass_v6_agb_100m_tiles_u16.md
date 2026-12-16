# ESA Biomass CCI v6.0 Global Forest Above-Ground Biomass (AGB) Map, Epoch 2020, 100 m 10x10-degree GeoTIFF Tiles (11250x11250), Native UInt16 Mg/ha (CEDA)

- Candidate id: `esacci_biomass_v6_agb_100m_tiles_u16`
- Width: uint16
- Quantity: Forest above-ground biomass (Mg/ha, integer) retrieved from ALOS-2 PALSAR-2 L-band + Sentinel-1 C-band SAR (the Biomass CCI merged product), 100 m; 0 = no biomass / non-forest / water
- Source: https://catalogue.ceda.ac.uk/uuid/95913ffb6467447ca72c4e9d8cf30501
- Resources: https://dap.ceda.ac.uk/neodc/esacci/biomass/data/agb/maps/v6.0/geotiff/2020/, https://dap.ceda.ac.uk/neodc/esacci/biomass/data/agb/maps/v6.0/geotiff/2020/N00E010_ESACCI-BIOMASS-L4-AGB-MERGED-100m-2020-fv6.0.tif, https://dap.ceda.ac.uk/neodc/esacci/biomass/data/agb/maps/v6.0/00README_catalogue_and_licence.txt
- License: ESA CCI Biomass terms and conditions (any user, any purpose, attribution required)
- License evidence: https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_biomass_terms_and_conditions_v2.pdf
- License quote: The CCI datasets held on the CCI Open Data Portal may be used by any user for any purpose, with the following terms and conditions: 1) Users of the CCI data are required to acknowledge the ESA Climate Change Initiative and the Biomass CCI project together with the individual data providers if the data are used in a presentation or publication.
- Natural record: One 10x10-degree AGB GeoTIFF tile (11250x11250 UInt16, LZW strips of 1 row, predictor 1) = one sample, full decoded tile row-major
- Estimated samples: 3
- Estimated primary values: 379,687,500
- Estimated download bytes: 350,000,000
- Estimated primary bytes: 759,375,000
- Decode path: curl the pinned tile (Accept-Ranges ok; 116,249,135 bytes for N00E010) -> classic TIFF IFD (struct): StripOffsets 273 / StripByteCounts 279, 11250 strips -> pure-Python LZW per strip -> LE uint16. Validated in the probe by range-fetching 100 strips (5 bands of 20 rows) and decoding them with the stdlib LZW.
- Novelty kind: new_quantity
- Measurement type: aboveground_biomass_raster
- Instrument line: esa_cci_biomass_alos2_s1_merged
- Archive collection: dap.ceda.ac.uk/neodc/esacci/biomass
- Novelty evidence: novelty.py --url dap.ceda.ac.uk/neodc/esacci/biomass: the same host is used only by esacci_sm_combined_daily_soil_moisture_f32 (different ECV, float32) and the UK-DALE recipe. Term search finds no biomass raster anywhere, local or downstream (only usda_fia tree measurements f32, a tabular field inventory). No aboveground_biomass type in --vocabulary. The 16-bit canopy-like raster is absent (ctrees canopy height is u8).
- Homogeneity: Single product (AGB MERGED, fv6.0, epoch 2020), single unit (integer Mg/ha), single grid and generation. Exclude the AGB_SD sibling files (*_AGB_SD-*); one series. Choose 3 forest-dense tiles on different continents (e.g. N00E010 Congo, a central-Amazon tile, a Borneo/boreal tile). Same lattice and unit, so no regime mixing in units or scale.
- Risks: Only 3 samples fit under the 1e9 cap (253 MB per decoded tile). This is below the soft ~5 minimum; the alternative natural records (1000m/10000m NetCDF) are single global files and probably float. Rights: the 00README also says 'Please contact the CEDA helpdesk for access', but the dap.ceda.ac.uk files are anonymously downloadable, and the cited terms PDF grants any use with attribution (the same terms family as the accepted ESA CCI SM recipe). 45% zeros in the Congo-tile strips. The download is ~116 MB per tile.
- Probe evidence: The CEDA listing for v6.0/geotiff/2020 shows 598 .tif (299 AGB + 299 AGB_SD). HEAD N00E010 AGB: HTTP/2 200, content-length 116249135, accept-ranges bytes. 100 KB header range: TIFF 11250x11250, BitsPerSample 16, Compression 5 LZW, SampleFormat 1, RowsPerStrip 1, strip ~9.3 KB compressed. 100 decoded strips (1.125M values): 672 distinct, max 689, zero 45.5%, smooth spread 1-689 with no dominant value, zlib 2.65. Terms PDF text extracted.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_16bit/scout.20261215_230450_050100.jsonl`).
