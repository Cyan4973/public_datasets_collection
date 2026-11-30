# NOAA National Water Model v3.0 CONUS Retrospective (WRF-Hydro, AORC-forced) Hourly Channel Output: Simulated Streamflow on ~2.78M NHDPlus River Reaches, Native Packed Int32 (0.01 m3/s)

- Candidate id: `noaa_nwm_v3_retro_chrtout_streamflow_i32`
- Width: int32
- Quantity: Simulated river discharge per NWM channel reach. Stored as int32 packed by ncap2 pack_int(streamflow, 0.01, 0.0). Units: 0.01 m3/s. valid_range 0..5,000,000. _FillValue/missing_value -999900.
- Source: https://registry.opendata.aws/nwm-archive/
- Resources: https://noaa-nwm-retrospective-3-0-pds.s3.amazonaws.com/?list-type=2&prefix=CONUS/netcdf/CHRTOUT/2018/&max-keys=3, https://noaa-nwm-retrospective-3-0-pds.s3.amazonaws.com/CONUS/netcdf/CHRTOUT/2018/201801010000.CHRTOUT_DOMAIN1, https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/nwm-archive.yaml
- License: NOAA Open Data (no restrictions)
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/nwm-archive.yaml
- License quote: License: Open Data. There are no restrictions on the use of this data.
- Natural record: One hourly CHRTOUT_DOMAIN1 NetCDF4 file, i.e. a CONUS-wide snapshot of the streamflow variable over all channel reaches in file (feature_id) order. One sample = one hour, about 2.78M int32 values (about 11.1 MB).
- Estimated samples: 30
- Estimated primary values: 83,300,000
- Estimated download bytes: 1,390,000,000
- Estimated primary bytes: 333,000,000
- Decode path: curl the pinned hourly files (each about 46.3 MB, e.g. 30 timestamps spread over 1979-2023 across months and hours). Pure-stdlib HDF5: reuse the h5lite.py approach from datasets/esacci_sm_combined_daily_soil_moisture_f32/scripts (superblock, object headers, chunk B-tree, zlib deflate, optional shuffle) to read the dataset 'streamflow' (int32 LE). Keep the raw packed int32 as the native stored value. Drop or flag -999900 fill per the missing-value policy. Self-test the reader on a synthetic HDF5 file.
- Novelty kind: new_quantity
- Measurement type: sim_river_network_streamflow
- Instrument line: noaa_owp_nwm_v3_wrf_hydro_channel_routing
- Archive collection: noaa-nwm-retrospective-3-0-pds.s3.amazonaws.com/CONUS/netcdf/CHRTOUT
- Novelty evidence: novelty.py --url on the noaa-nwm-retrospective-3-0-pds host: no URL matches, no registry or ledger hits. Term 'streamflow' only matches measured USGS NWIS daily series at 64-bit (local usgs_daily_values_large / usgs_nwis_streamflow_daily; downstream usgs_streamflow_f64). No simulated river-network hydrology family exists at any width, and no streamflow of any kind exists at 32-bit. This is a model-output snapshot over a 2.78M-node river graph, not a station time series.
- Homogeneity: One model (NWM v3.0 retrospective), one variable, one packing (scale 0.01, offset 0), one domain (CONUS), and one file layout across all samples. Samples differ only in valid time. Exclude AK/HI/PR domains and other CHRTOUT variables (velocity, q_lateral, qBucket, ...) to keep one quantity.
- Risks: Heavy-tailed positive integers: most headwater reaches are tiny (0-100 counts) and big rivers reach about 1e6-5e6, so the upper byte is rarely used but bytes 2-3 are often used. A WEAK byte-gate verdict against heavy-tailed u32 families is possible (tor sbws bw_mean was rejected as similar to a CMS photon family), although the river-network ordering adds spatial correlation that those lack. Feature count is approximate (about 2.78M); the builder should confirm it from the dataspace. Download-to-keep ratio is about 4:1 because each file also holds 5 other packed variables plus coordinates. File bytes have not been fetched beyond a 300 KB header.
- Probe evidence: S3 ListObjectsV2 on CONUS/netcdf/CHRTOUT/2018/ returned keys 201801010000/0100/0200.CHRTOUT_DOMAIN1 of size 46,334,487 / 46,331,414 / 46,329,122 bytes. A 300 KB range GET of the first file returned an HDF5 signature. Header strings include 'streamflow', 'feature_id', the history line 'ncap2 -O -s streamflow=pack_int(streamflow,0.01,0.0) ...', 'ncatted ... valid_range,streamflow,o,l,0,5000000' and '_FillValue,streamflow,o,l,-999900'. The registry yaml has the ARN arn:aws:s3:::noaa-nwm-retrospective-3-0-pds and the license quoted above.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_135359_601445.jsonl`).
