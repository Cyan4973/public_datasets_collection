# NOAA MRMS (Multi-Radar/Multi-Sensor) CONUS 18-dBZ Echo-Top Height Mosaics (7000x3500, 0.01 deg), Native GRIB2 PNG-Packed (Template 5.41) 16-bit Codes as UInt16, 2024

- Candidate id: `noaa_mrms_conus_echotop18_codes_u16`
- Width: uint16
- Quantity: Height (km MSL) of the 18 dBZ radar echo top from the WSR-88D multi-radar 3-D mosaic, stored as GRIB2 template-5.41 integer codes X with value_km = (R + X)/10^3, R = -3000, D = 3 (codes 0 and 2000 are the two background states: outside coverage and no echo; echo heights mostly on a 500 m beam lattice)
- Source: https://registry.opendata.aws/noaa-mrms-pds/
- Resources: https://noaa-mrms-pds.s3.amazonaws.com/?list-type=2&prefix=CONUS/EchoTop_18_00.50/20240601/, https://noaa-mrms-pds.s3.amazonaws.com/CONUS/EchoTop_18_00.50/20240715/MRMS_EchoTop_18_00.50_20240715-210042.grib2.gz, https://noaa-mrms-pds.s3.amazonaws.com/CONUS/EchoTop_18_00.50/20240115/MRMS_EchoTop_18_00.50_20240115-210040.grib2.gz
- License: NOAA NODD open data (public, no restrictions; attribution requested)
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-mrms-pds.yaml
- License quote: NOAA data disseminated through NODD are open to the public and can be used as desired. ... NOAA requests attribution for the use or dissemination of unaltered NOAA data.
- Natural record: One complete CONUS EchoTop_18 analysis field (one GRIB2 message, one .grib2.gz object): 7000 x 3500 = 24,500,000 codes
- Estimated samples: 12
- Estimated primary values: 294,000,000
- Estimated download bytes: 12,000,000
- Estimated primary bytes: 588,000,000
- Decode path: curl the .grib2.gz (day-prefix listing to resolve the exact 2-min timestamp nearest 21:00 UTC); gzip.open; walk GRIB2 sections; Section 5 must be template 5.41, nbits 16, R=-3000, E=0, D=3; Section 6 bitmap indicator 255; Section 7 payload is a complete PNG (IHDR 7000x3500, bit depth 16, colour type 0); concatenate IDAT, zlib.decompress, undo PNG scanline filters 0-4 (all occur), big-endian -> little-endian uint16. Pure stdlib (probe decoded a full field in 8.6 s).
- Novelty kind: new_quantity
- Measurement type: weather_radar_echo_top_height
- Instrument line: NOAA/NSSL MRMS multi-radar mosaic of the WSR-88D network (EchoTop_18 product)
- Archive collection: noaa-mrms-pds.s3.amazonaws.com/CONUS
- Novelty evidence: novelty.py --url .../CONUS/EchoTop_18_00.50/ --terms echotop 'echo top': no URL, recipe, registry, ledger or downstream matches; no noaa-mrms-pds recipe exists. --type weather_radar_echo_top_height: 0 members. Nearest corpus radar families are dwd_radolan_rw_precip_i16 (precip accumulation), noaa_nexrad_level3_nids_radials_u8, sevir VIL u8, NEXRAD ZDR u16 - none is a height field with a two-state background and beam-lattice values.
- Homogeneity: One product (EchoTop_18_00.50), one grid (CONUS 0.01 deg, 7000x3500), one packing regime (template 5.41, 16 bits, R=-3000, D=3 checked per message), one MRMS year (2024), one analysis time per sample (~21:00 UTC, 15th of each month). No sibling products (EchoTop_30/50/60, VIL, MESH) mixed in.
- Risks: Each natural record is 49 MB so only ~12-16 samples fit the 1 GB cap (recommend 12, ~588 MB). Very high compressibility (zlib ~56x on probe) - winter fields are even sparser (file 487 KB vs 1.38 MB in July); background code 2000 ~65% (below 80% fill warning since 'no coverage' code 0 takes a fixed ~33%). MRMS software version upgrades during 2024 could change packing params - download.sh should assert R/E/D/nbits per message. Weather-radar-derived family exists (RADOLAN) though the quantity differs.
- Probe evidence: Listed bucket products (CONUS/EchoTop_18_00.50 present 20201014..present; 2024-01-15, 2024-07-15, 2024-12-15 21:00 files listed, 0.49-1.39 MB). Parsed headers: sec3 npts 24,500,000 Ni,Nj 7000x3500; sec5 tmpl 41 R -3000 D 3 nbits 16; sec7 starts with PNG signature. Fully decoded MRMS_EchoTop_18_00.50_20240601-18xxxx (932 KB gz): PNG 7000x3500 16-bit gray, filters {1:2271,2:946,4:195,3:42,0:46}; distinct 3648; top codes 2000 (15.83M), 0 (8.18M), 8000, 7000, 7500, 6500, 8500, 6000 (~10-15k each); max 22000; zlib(6) ratio 56.1.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_16bit/scout.20261215_224640_623380.jsonl`).
