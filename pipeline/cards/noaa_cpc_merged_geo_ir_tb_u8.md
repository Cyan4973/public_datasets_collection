# NOAA CPC Globally Merged Full-Resolution (~4 km) Geostationary IR Brightness Temperature (MERGIR source files, Tb-75 K, 1-byte), Half-Hourly 9896x3298 Global Frames UInt8

- Candidate id: `noaa_cpc_merged_geo_ir_tb_u8`
- Width: uint8
- Quantity: ~11 um window-channel brightness temperature merged from all geostationary imagers (GOES-East/West, Meteosat, Himawari), zenith-angle corrected, stored natively as one unsigned byte = Tb - 75 K (255 = missing)
- Source: https://www.cpc.ncep.noaa.gov/products/global_precip/html/wpage.full_res.shtml
- Resources: https://ftp.cpc.ncep.noaa.gov/precip/4.IR/, https://ftp.cpc.ncep.noaa.gov/precip/4.IR/merg_2025060900_4km-pixel.bz2, https://ftp.cpc.ncep.noaa.gov/precip/global_full_res_IR/merg_4km-pixel.ctl
- License: US Government work / public domain (NOAA NWS NCEP Climate Prediction Center)
- License evidence: https://www.weather.gov/disclaimer
- License quote: The information on National Weather Service (NWS) Web pages are in the public domain, unless specifically noted otherwise, and may be used without charge for any lawful purpose so long as you do not: 1) claim it is your own ...
- Natural record: One half-hourly global frame: a 9896 x 3298 uint8 grid (60S-60N, 0.0364 deg). Each hourly bz2 file holds two consecutive frames (:00 and :30), each 32,636,008 bytes. One sample = one frame.
- Estimated samples: 24
- Estimated primary values: 783,264,192
- Estimated download bytes: 260,000,000
- Estimated primary bytes: 783,264,192
- Decode path: curl the pinned hourly merg_YYYYMMDDHH_4km-pixel.bz2 files from the fixed 4.IR directory (216 files: 2025-06-09..14, 2025-11-05, 2026-02-04..05, ~21-22 MB each). Decompress with Python stdlib bz2. Check length = 2 x 9896 x 3298. Split into two frames and write the raw uint8 bytes as-is (GrADS ctl: little_endian, yrev, UNDEF 255, value = Tb - 75 K). Suggest 12 files spread over distinct days and hours, giving 24 frames.
- Novelty kind: new_source
- Measurement type: sat_radiance_raster
- Instrument line: cpc_merged_geostationary_ir_11um
- Archive collection: ftp.cpc.ncep.noaa.gov/precip/4.IR
- Novelty evidence: novelty.py --url https://ftp.cpc.ncep.noaa.gov/precip/4.IR/ --terms 'merged IR' 'brightness temperature' mergir: no URL, registry or downstream matches. The nearest material is mpc_goes18_abi_cmi_c13_fulldisk_u16, a single-satellite 12-bit full-disk Tb at 16 bits. That is a different product, width and geometry. No geostationary IR Tb exists at 8 bits. The 8-bit sat_radiance_raster members are Landsat MSS reflective DN and the Mars THEMIS mosaic. This is a global equirectangular multi-satellite Tb mosaic with a native 1-K byte quantization. Honest ranking: a new source and representation of an IR-Tb class already collected at 16 bits, not a new modality.
- Homogeneity: One CPC product, one quantity (Tb-75 K, 1 K steps), one grid and one generation process (CPC merge with zenith correction). All frames share the same 9896x3298 lattice. Missing (255) appears only in satellite gaps, not as a land mask, so fill is not dominant.
- Risks: (1) Pinning: 4.IR looks like a fixed ad-hoc staging set (unchanged since Feb 2026). global_full_res_IR is a rolling ~42-day window and must not be used. The full archive (GES DISC GPM_MERGIR) needs an Earthdata login. If 4.IR disappears the recipe breaks. (2) Rights: the CPC page notes a 3-day delay 'due to agreements with the European community' (Meteosat inputs). No use restriction is annotated, and NASA redistributes the same product openly, but the judge may want this justified. (3) Breadth: 'another NOAA gridded product of an already-collected variable class' (IR Tb at 16 bits) is discouraged by priorities. A smooth-field-with-cloud-edges byte raster might sit near existing 8-bit rasters on zlsim. (4) Each frame is ~32.6 MB. That is fine (collect, don't tile), but 24 frames is near 0.8 GB, so the builder may prefer ~16 frames.
- Probe evidence: Listing of https://ftp.cpc.ncep.noaa.gov/precip/4.IR/ shows 216 hourly .bz2 files over 9 dates (2025-06-09..14, 2025-11-05, 2026-02-04, 2026-02-05) at 21-22 MB each. A one-byte range GET returned HTTP 206. A 16-byte range read shows the bz2 magic 'BZh91AY&SY'. The GrADS ctl (merg_4km-pixel.ctl) documents XDEF 9896, YDEF 3298, 1-byte unsigned, 'Merged IR BT minus 75 (K)', UNDEF 255, half-hourly TDEF. The NWS disclaimer quote was fetched. No payload was downloaded.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_025901_770361.jsonl`).
