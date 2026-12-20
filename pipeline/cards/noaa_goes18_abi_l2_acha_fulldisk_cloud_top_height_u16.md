# NOAA GOES-18 ABI Level-2 Cloud Top Height (ACHAF, Enterprise ACHA Algorithm), Full-Disk 10 km Fixed-Grid Scans (1086x1086), Native Packed UInt16 'HT' (scale 0.3052 m, fill 65535 = space/clear sky), One Full-Disk Scan File per Sample from the NOAA NODD noaa-goes18 Bucket

- Candidate id: `noaa_goes18_abi_l2_acha_fulldisk_cloud_top_height_u16`
- Width: uint16
- Quantity: Retrieved geopotential height of the cloud top (metres) per 10 km ABI fixed-grid pixel from the operational GOES-R Enterprise AWG Cloud Height Algorithm (IR optimal estimation using ABI bands 13/14/15/16). Stored as native netCDF4 uint16 packed codes (HT = code * 0.30520370602607727 m, valid_range 0-65530), 65535 fill for off-disk space and cloud-free pixels
- Source: https://noaa-goes18.s3.amazonaws.com/index.html#ABI-L2-ACHAF/
- Resources: https://noaa-goes18.s3.amazonaws.com/?list-type=2&prefix=ABI-L2-ACHAF/2025/196/20/, https://noaa-goes18.s3.amazonaws.com/ABI-L2-ACHAF/2025/196/00/OR_ABI-L2-ACHAF-M6_G18_s20251960000220_e20251960009528_c20251960012131.nc, https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-goes.yaml
- License: LicenseRef-NOAA-NODD-Open-Data (U.S. Government work, 17 U.S.C. 105)
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-goes.yaml
- License quote: NOAA data disseminated through NODD are open to the public and can be used as desired. ... NOAA requests attribution for the use or dissemination of unaltered NOAA data.
- Natural record: One GOES-18 ABI Mode-6 full-disk ACHAF L2 netCDF4 file (one 10-minute full-disk scan): HT[1086,1086] uint16 = 1,179,396 values (2.36 MB)
- Estimated samples: 183
- Estimated primary values: 215,829,468
- Estimated download bytes: 290,000,000
- Estimated primary bytes: 431,658,936
- Decode path: curl the .nc from https://noaa-goes18.s3.amazonaws.com/ABI-L2-ACHAF/<YYYY>/<DDD>/<HH>/ (S3 ListObjectsV2 for discovery). Pure-stdlib HDF5: reuse datasets/noaa_goes16_glm_lcfa_event_energy_u16/scripts/h5lite.py (superblock v2, dense links, v1 chunk B-tree). Variable 'HT': shape (1086,1086), datatype uint16 LE, chunk 181x181, filters shuffle(2)+deflate(1). Per chunk: zlib.decompress, un-shuffle (element size 2), scatter into C order. Emit the stored uint16 codes unchanged (keep 65535 fill in place and count it). Verified in the probe: h5lite decoded the whole grid without error.
- Novelty kind: new_quantity
- Measurement type: cloud_top_height_retrieval
- Instrument line: GOES-R ABI (GOES-18) Level-2 Enterprise Cloud Height Algorithm (ACHA), full-disk 10 km
- Archive collection: NOAA NODD noaa-goes18 (AWS Open Data), ABI-L2-ACHAF
- Novelty evidence: novelty.py --url noaa-goes18 host: same host only (noaa_goes_abi_flood_dcom_water_detection_u8); --terms 'cloud top height': no match in recipes, registry, ledger, downstream or downstream_registry. No ABI-L2 retrieval product other than CMI band 13 (mpc_goes18_abi_cmi_c13_fulldisk_u16, a brightness temperature) and the flood GeoTIFF u8 is in the corpus. measurement_type cloud_top_height_retrieval is absent from --vocabulary (nearest: cloud_top_pressure_retrieval u8 ISCCP codes).
- Homogeneity: Single variable (HT), single satellite (GOES-18 West), single product version and fixed 10 km full-disk grid, single unit and lattice (0.3052 m per code). One scan per sample at a fixed UTC hour (suggest 20:00 UTC every other day of calendar 2025; the algorithm is IR-only, so day and night are the same regime). Do not mix GOES-16/19 or the 2 km ACHA2KMF product. DQF may be emitted as auxiliary only.
- Risks: (1) Same ABI instrument line as the accepted band-13 CMI u16 family: cloud fields are spatially correlated with C13 BT, so a screener may argue same modality. Counter: this is a retrieved geophysical height with a fragmented clear-sky fill mask, a different lattice and full upper-byte use. (2) Fill (space plus clear sky) was 34% in the probe and varies by scene. Below the 80% warning, but the builder should record fill per sample. (3) The GOES-R L2 files carry the legacy global attribute license='Unclassified data. Access is restricted to approved users only.'; the accepted GOES recipes document it as contradicted by the anonymous NODD distribution. (4) At 1.2M values per sample the scans are modest; take enough of them (about 180).
- Probe evidence: 2026-12-20: S3 list of ABI-L2-ACHAF/2025/196/ OK (files about 1.58 MB, every 10 min); prefixes 2022-2026 present. Fetched one 1,603,816-byte file (s20251962000...) into /tmp and decoded HT with h5lite. Attributes: scale_factor 0.30520370602607727, _FillValue 65535, valid_range [0,65530], units m, chunk (181,181), filters shuffle+deflate. Stats: 1,179,396 values, 49,787 distinct, fill 65535 34.2%, valid min 0 max 53975, order-0 entropy 10.58 bits, zlib-9 ratio 1.54; deltas of valid values concentrated near 0 (0: 9,489, +/-1..4 common) with heavy tails at cloud edges.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_074946_690205.jsonl`).
