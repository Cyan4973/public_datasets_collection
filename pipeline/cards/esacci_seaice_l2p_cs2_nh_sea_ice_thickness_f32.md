# ESA Sea Ice CCI v3.0 L2P CryoSat-2 SIRAL Northern-Hemisphere Along-Track Sea-Ice Thickness (300 m, daily trajectory files, m), Native Float32

- Candidate id: `esacci_seaice_l2p_cs2_nh_sea_ice_thickness_f32`
- Width: float32
- Quantity: Along-track Arctic sea-ice thickness in metres, at 300 m resolution, derived by AWI's pysiral 0.9.6 from CryoSat-2 SIRAL radar freeboard. sea_ice_thickness is the file's declared key_variable. Alternative primary: radar_freeboard, if the builder prefers the closest-to-measurement field.
- Source: https://catalogue.ceda.ac.uk/uuid/c6504378f78c4ecd9f839b0434023eff
- Resources: https://dap.ceda.ac.uk/neodc/esacci/sea_ice/data/sea_ice_thickness/L2P/cryosat2/v3.0/NH/, https://dap.ceda.ac.uk/neodc/esacci/sea_ice/data/sea_ice_thickness/L2P/cryosat2/v3.0/NH/2019/03/ESACCI-SEAICE-L2P-SITHICK-SIRAL_CRYOSAT2-NH-20190301-fv3p0.nc, https://dap.ceda.ac.uk/neodc/esacci/sea_ice/data/sea_ice_thickness/L2P/cryosat2/v3.0/NH/00README_catalogue_and_licence.txt
- License: ESA Sea Ice CCI terms (any user, any purpose, with acknowledgement); public, no registration
- License evidence: https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_seaice_terms_and_conditions.pdf
- License quote: The CCI datasets held on the CCI Open Data Portal may be used by any user for any purpose, with the following terms and conditions: Users of the CCI data are required to acknowledge the ESA Climate Change Initiative and the Sea Ice CCI project
- Natural record: One daily L2P trajectory file (all CryoSat-2 Arctic sea-ice passes of one day): the 1-D sea_ice_thickness float32 array over valid points. Estimated 60k-150k values per day (not measured: the file is 5.0-5.4 MB compressed with about 15 variables).
- Estimated samples: 212
- Estimated primary values: 21,000,000
- Estimated download bytes: 1,100,000,000
- Estimated primary bytes: 85,000,000
- Decode path: curl the daily .nc files for one full NH winter (e.g. 2018-10-01 to 2019-04-30, about 212 files) from the anonymous CEDA HTTP listing. The files are NetCDF4 / HDF5 1.12 (v2 object headers, fractal heap and v2 B-tree seen in the header), so extend the in-repo pure-stdlib h5lite.py (esacci_sm recipe) to v2 link and heap structures. Decode sea_ice_thickness float32 with zlib and shuffle, and drop NaN/_FillValue per the missing-value policy.
- Novelty kind: new_quantity
- Measurement type: sea_ice_thickness_altimetry
- Instrument line: cryosat2_siral_pysiral_awi
- Archive collection: dap.ceda.ac.uk/neodc/esacci/sea_ice
- Novelty evidence: novelty.py --url: shares the CEDA esacci path prefix with the accepted soil-moisture recipe (a different ECV and sensor) and the host with a u16 UK-DALE recipe. Term matches: only Jason-3 waveforms mention 'sea ice'. No freeboard or sea-ice-thickness family exists locally or downstream at any width. The registry has only a superseded NOAA sea-ice concentration u8 raster (a gridded product, not along-track altimetry). This is cryosphere radar-altimetry geophysics as an irregular trajectory series, not a smooth grid.
- Homogeneity: One satellite and sensor (CryoSat-2 SIRAL, SAR/SARin modes as processed by pysiral), one product version (v3.0, fv3p0), one hemisphere and one winter season, one variable and unit (m). SH files and summer months (not produced in NH) are excluded.
- Risks: The values are continuous noisy f32 (0-5 m with lead/floe noise). A WEAK byte-gate verdict is plausible, since the gate keeps rejecting smooth or noisy geophysical f32 (ITS_LIVE, FIRE density). Being an along-track series with retracker noise and abrupt floe/lead jumps helps but is not guaranteed. The per-day value count is an estimate. NaN density is unknown and may need valid-only extraction. HDF5 v2 structures need reader work, which risks needs_tooling. Thickness is a derived L2 product (freeboard plus snow climatology and densities): radar_freeboard is closer to the measurement. Of the four candidates considered (OMPS was dropped), this is the weakest one returned.
- Probe evidence: The CEDA listing of NH/ shows year directories 2010-2020 plus 00README_catalogue_and_licence.txt ('Public data: access to these data is available to both registered and non-registered users'). The NH/2019/03/ listing shows daily files of 5,008,104 / 5,377,077 / 5,322,946 bytes; a HEAD request confirmed content-length 5008104. A 300 KB range GET returned the HDF5 signature and attributes key_variables=sea_ice_thickness, processing_level 'Level-2 Pre-processed (l2p)', spatial_resolution '300 m', cdm_data_type Trajectory, creator AWI, and license 'ESA CCI Data Policy: free and open access'. The terms PDF was fetched and its text extracted (quoted above).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_135359_601445.jsonl`).
