# MODIS MCD64A1 v061 Monthly Burned-Area Product: Per-Pixel Burn Date (Day of Year 1-366; 0 Unburned, -1 Unmapped, -2 Water) over Peak-Season Savanna Fire Tiles, 500 m Sinusoidal (2400x2400), Native Int16 (Microsoft Planetary Computer)

- Candidate id: `mpc_modis_mcd64a1_burn_date_i16`
- Width: int16
- Quantity: Ordinal day of year of detected burning per 500 m pixel within the month (1-366), with native codes 0 unburned, -1 unmapped, -2 water
- Source: https://planetarycomputer.microsoft.com/dataset/modis-64A1-061
- Resources: https://planetarycomputer.microsoft.com/api/stac/v1/collections/modis-64A1-061, https://modiseuwest.blob.core.windows.net/modis-061-cogs/MCD64A1/20/10/2023213/MCD64A1.A2023213.h20v10.061.2023284074655_Burn_Date.tif, https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs
- License: NASA EOSDIS data use guidance (NASA-mission data CC0 / no restrictions; LP DAAC)
- License evidence: https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance
- License quote: Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0). While there are no restrictions on the use of these data, data users are very strongly urged to cite the data used in their work products.
- Natural record: One MCD64A1 monthly tile Burn_Date COG (2400x2400 Int16, deflate, 512x512 tiles) = one sample
- Estimated samples: 40
- Estimated primary values: 230,400,000
- Estimated download bytes: 50,000,000
- Estimated primary bytes: 460,800,000
- Decode path: STAC search -> anonymous SAS token -> curl the COG (~1.3 MB) -> TIFF IFD (struct) -> zlib per tile -> crop padding -> LE int16. Validated in the probe.
- Novelty kind: new_quantity
- Measurement type: burned_area_date_raster
- Instrument line: modis_terra_aqua_mcd64
- Archive collection: planetarycomputer.microsoft.com/modis
- Novelty evidence: The only MODIS fire material in the corpus is modis_active_fire_mask_u8 (MOD14 thermal-anomaly class codes, 8-bit, a different product). No burned-area or burn-date family exists locally or downstream. This is a sparse, piecewise-constant ordinal-date raster at 16 bits, a regime absent from the 16-bit geo rasters (smooth NDVI/SST/DEM/clay).
- Homogeneity: Single product (MCD64A1 v061, combined Terra+Aqua by design), Burn_Date asset only (not First_Day/Last_Day/Uncertainty/QA). Select high-burn savanna tile-months (e.g. southern Africa h19v10-h21v10, Jun-Sep; northern Africa h18v08-h20v08, Dec-Feb; northern Australia h30v10-h31v10, Aug-Oct) with a burned-pixel share >=5% computed at build time; evenly spaced across 2019-2023.
- Risks: Highest gate risk of this set: fill dominance. Even a peak tile-month (h20v10, Aug 2023) is 91% zeros with only 33 distinct values (zlib 24x), so the >=80% one-value fill warning will fire and the judge may see it as low-information sparse material. Burn-date values are day-of-year ordinals (a date-like quantity), which could draw the 'calendar decomposition proxy' objection. I'd argue it is a measured event-timing field, but that is debatable. Rank this last.
- Probe evidence: STAC item_assets: Burn_Date int16 (unit Day). Downloaded the h20v10 2023-08 Burn_Date COG (1,341,342 bytes) via an anonymous SAS token: 2400x2400, deflate, 512 tiles, SampleFormat 2, nodata '-1'. Cropped stats: 0 91.05%, -2 0.84%, burned DOY values 214-240 spread ~0.2-0.5% each, 33 distinct, zlib 24.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_16bit/scout.20261215_230450_050100.jsonl`).
