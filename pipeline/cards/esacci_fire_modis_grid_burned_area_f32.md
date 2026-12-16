# ESA Fire Climate Change Initiative (Fire_cci) MODIS Burned Area Grid Product v5.1 (University of Alcala, 0.25 deg, 2001-2020): Monthly Global Total Burned Area per Cell (m2), Native Float32 netCDF-3

- Candidate id: `esacci_fire_modis_grid_burned_area_f32`
- Width: float32
- Quantity: Monthly total burned area per 0.25-degree cell (variable burned_area, units m2, shape time x 720 lat x 1440 lon). It is the sum of MODIS 250 m burned-pixel areas within each cell: about 97.9% exact zeros, and the non-zero cells are integer-valued floats from 53,664 to 6.9e8 m2.
- Source: https://catalogue.ceda.ac.uk/uuid/3628cb2fdba443588155e15dee8e5352
- Resources: https://dap.ceda.ac.uk/neodc/esacci/fire/data/burned_area/MODIS/grid/v5.1/, https://dap.ceda.ac.uk/neodc/esacci/fire/data/burned_area/MODIS/grid/v5.1/2010/20100801-ESACCI-L4_FIRE-BA-MODIS-fv5.1.nc
- License: ESA CCI Fire terms and conditions: use by any user for any purpose, with acknowledgement and citation (CEDA record: Open Access).
- License evidence: https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_fire_terms_and_conditions.pdf
- License quote: The CCI datasets held on the CCI Open Data Portal may be used by any user for any purpose, with the following terms and conditions: 1) Users of the CCI data are required to acknowledge the ESA Climate Change Initiative and the Fire CCI project together with the individual data providers ...
- Natural record: One monthly global grid file (YYYYMM01-ESACCI-L4_FIRE-BA-MODIS-fv5.1.nc). One sample = that month's burned_area field (720x1440 = 1,036,800 float32 values, row-major lat x lon).
- Estimated samples: 120
- Estimated primary values: 124,416,000
- Estimated download bytes: 510,000,000
- Estimated primary bytes: 497,664,000
- Decode path: The files are classic netCDF-3 (magic 'CDF\x01'). Every file is exactly 95,419,576 bytes with the same layout. A pure-stdlib header parser (tested: dims, attributes, var vsize/begin) finds burned_area at begin=33976 with vsize=4,147,200 bytes. download.sh can fetch the first 64 KB of the header plus one curl -r range for that variable only, so the 75 MB vegetation-class block is never downloaded. The build checks the header offset again, unpacks the big-endian >f4 values and writes them little-endian float32. No missing-value fill is present (no NaN or negatives in the probe). To stay well under the 1 GB cap, take 120 of the 240 months (2001-2020, e.g. every second month), or all months of chosen years.
- Novelty kind: new_quantity
- Measurement type: burned_area_raster
- Instrument line: terra_modis_fire_cci_v51
- Archive collection: dap.ceda.ac.uk/neodc/esacci
- Novelty evidence: novelty.py --url on the grid directory with terms fire_cci, 'burned area' and firecci: no recipe, registry, ledger or downstream matches. The only URL overlap is the same CEDA host prefix used by esacci_sm (soil moisture f32) and esacci_biomass (u16), which are different products. --type burned_area_raster: 0 members. The only fire material in the corpus is modis_active_fire_mask_u8 (8-bit) and the screened-out MCD64A1 burn-date i16. No 32-bit burned-area family exists locally or downstream.
- Homogeneity: Single variable, single unit (m2), single algorithm version (FireCCI51, MODIS 250 m, Univ. Alcala), single fixed 0.25-degree grid, monthly composites. Only burned_area is kept. standard_error, fraction_of_burnable_area, fraction_of_observed_area, number_of_patches and the 18-class vegetation breakdown are siblings or derivatives and are left out.
- Risks: (1) Very sparse (98% zeros), so the floor values are cheap. The judge may want the zero fraction reported. Seasonal and regional variety keeps it non-trivial, and every sample is a whole natural month. (2) The byte gate could match it to another sparse float32 grid, such as the pending CPC CONUS daily precipitation (gauge_precip_analysis_grid) or CESM precipitation. Burned area is far sparser (about 98% vs about 50% zeros), holds integer-valued floats on per-latitude pixel-area multiples, and zlib compresses it 49x. (3) CEDA DAP can be slow, so use curl -C - and retries. (4) A 120-of-240 month subset must be documented as a coherent rule (e.g. every second month), not an arbitrary pick.
- Probe evidence: 2026-12-16: the directory listing of /v5.1/ shows years 2001-2020, and /2010/ lists 12 monthly .nc files of 95,419,576 bytes each. A 64 KB range GET of the 20100801 header parsed with a stdlib netCDF-3 parser: dims lat=720, lon=1440, vegetation_class=18; burned_area >f4 at begin 33976, vsize 4147200, units m2; global attribute license='ESA CCI Data Policy: free and open access'. A range GET of exactly that variable (4,147,200 bytes) gave 1,036,800 values: zero fraction 0.9791, 21,718 non-zero, min 53,664, median 9,176,658, max 687,015,104, all integer-valued, 3,606 distinct non-zero values, no NaN or negatives, zlib-9 ratio 49.2x. The CEDA catalogue record names the Fire CCI terms PDF, whose text was extracted and quoted above.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_032611_940411.jsonl`).
