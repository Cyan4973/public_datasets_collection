# ESA CCI Soil Moisture v09.2 COMBINED (active+passive microwave) Daily Global Volumetric Surface Soil Moisture, 0.25 deg, Native Float32

- Candidate id: `esacci_sm_combined_daily_soil_moisture_f32`
- Width: float32
- Quantity: Volumetric surface soil moisture (m^3/m^3; values about 0.0-0.6), merged from scatterometer and radiometer retrievals (ASCAT, AMSR2, SMAP, SMOS and others) on a daily 1440x720 global grid. Valid only over unfrozen, non-densely-vegetated land.
- Source: https://catalogue.ceda.ac.uk/uuid/d4e66299f5054129b8076fb7502949e1
- Resources: https://dap.ceda.ac.uk/neodc/esacci/soil_moisture/data/daily_files/COMBINED/v09.2/2020/, https://dap.ceda.ac.uk/neodc/esacci/soil_moisture/data/daily_files/COMBINED/v09.2/00README_catalogue_and_licence.txt, https://dap.ceda.ac.uk/neodc/esacci/soil_moisture/data/daily_files/COMBINED/v09.2/2020/ESACCI-SOILMOISTURE-L3S-SSMV-COMBINED-20200101000000-fv09.2.nc
- License: ESA CCI Soil Moisture terms and conditions (CEDA: 'Permitted Use: Any'; file attribute 'ESA CCI Data Policy: free and open access'), citation required
- License evidence: https://catalogue.ceda.ac.uk/uuid/d4e66299f5054129b8076fb7502949e1
- License quote: Use of these data is covered by the following licence(s): https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_soilmoisture_terms_and_conditions_v2.pdf ... Permitted Use: Any. ... Public data: access to these data is available to both registered and non-registered users. (NetCDF global attribute license = 'ESA CCI Data Policy: free and open access.')
- Natural record: One daily global file (ESACCI-SOILMOISTURE-L3S-SSMV-COMBINED-YYYYMMDD000000-fv09.2.nc). The sample is the 'sm' variable's valid cells in row-major order, with fill (NaN/-9999) removed; the full calendar year 2020 gives 366 samples.
- Estimated samples: 366
- Estimated primary values: 44,000,000
- Estimated download bytes: 520,000,000
- Estimated primary bytes: 176,000,000
- Decode path: NetCDF-4 (HDF5). The probed file starts with the \x89HDF signature. sm is a single deflate+shuffle chunk that decompresses to 4,147,200 bytes (= 1440*720*4) of little-endian float32 after unshuffle; sm_uncertainty is a second same-size chunk. A pure-stdlib HDF5 walker locates the 'sm' dataset by name. Drop non-finite and -9999 cells.
- Novelty kind: new_quantity
- Measurement type: soil_moisture_grid
- Instrument line: esa_cci_sm_combined_microwave
- Archive collection: dap.ceda.ac.uk/neodc/esacci/soil_moisture
- Novelty evidence: novelty.py --url https://dap.ceda.ac.uk/neodc/esacci/soil_moisture/ --terms 'soil moisture' esacci: only a same-host match with ceda_ukdale_iam_appliance_power_u16 (an unrelated CEDA dataset). No soil-moisture recipe, registry row, ledger row or downstream family. geo_product_raster holds 16 families (land cover, NDVI, snow, SST, wind, ShakeMap, WorldClim), but none is a microwave soil-water retrieval. The proposed type, soil_moisture_grid, matches the granularity of snow_water_equivalent_grid.
- Homogeneity: One product (COMBINED), one version (v09.2), one grid and one unit, for 366 consecutive days of 2020. Do not mix in the ACTIVE (percent-saturation units) or PASSIVE products. Valid coverage varies seasonally (about 7.5% of cells on 2020-01-01 with NH frozen, more in NH summer). The measured median valid count must stay well above 1,000 values per day, which holds at about 78k or more.
- Risks: Fill-dominated source rasters, so valid-cell extraction is mandatory and must be documented. The license is a CCI-specific terms PDF; its text could not be machine-extracted here, but CEDA states 'Permitted Use: Any' and the file attribute says free and open access. The judge should read the PDF. Retrieval values are smooth and quantized by the merging algorithm, so they may fall near other f32 geophysical rasters (worldclim, GWA wind); the gate decides.
- Probe evidence: The CEDA HTTP index lists 366 .nc files for v09.2/2020, about 1.41-1.44 MB each. Fetched 2020-01-01 (1,409,557 bytes): the HDF5 signature is present, and the unshuffled sm chunk has 7.49% valid values with q0..q90 of 0.0, 0.08, 0.113, 0.151, 0.192, 0.232, 0.271, 0.312 (m^3/m^3). The 00README gives the licence link and public, non-registered access.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_32bit/scout.20261129_212806_619227.jsonl`).
