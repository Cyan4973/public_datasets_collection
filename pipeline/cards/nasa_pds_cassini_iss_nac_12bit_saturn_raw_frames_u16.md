# Cassini ISS Narrow-Angle Camera Raw EDR Frames in Native 12-bit Mode (DATA_CONVERSION_TYPE=12BIT, Lossless, FULL 1024x1024) of Saturn and its Rings across the Mission (PDS COISS_2001-2116), Native 12-bit DN as UInt16, One Frame per Sample

- Candidate id: `nasa_pds_cassini_iss_nac_12bit_saturn_raw_frames_u16`
- Width: uint16
- Quantity: Raw CCD digital numbers of the Cassini ISS NAC in the on-board 12-bit (no 12-to-8 LUT) readout: Saturn disk, limb and ring scenes, DN 0..4095 at 29 e-/DN or 12 e-/DN gain. The 24-byte binary line prefix is stripped.
- Source: https://pds-imaging.jpl.nasa.gov/data/cassini/cassini_orbiter/
- Resources: https://pds-imaging.jpl.nasa.gov/data/cassini/cassini_orbiter/coiss_2050/index/index.tab, https://pds-imaging.jpl.nasa.gov/data/cassini/cassini_orbiter/coiss_2050/index/index.lbl, https://pds-imaging.jpl.nasa.gov/data/cassini/cassini_orbiter/coiss_2050/data/1604811666_1604906891/N1604900248_1.IMG, https://pds-imaging.jpl.nasa.gov/data/cassini/cassini_orbiter/coiss_2050/data/1604811666_1604906891/N1604900248_1.LBL
- License: NASA SMD Open Scientific Data Policy (public NASA PDS mission data); the same license basis as the accepted nasa_pds_cassini_iss_nac_lut8_raw_u8
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: NASA SMD policy: scientific data from NASA missions are made publicly available, without restriction, to the scientific community and the public (PDS archive data are freely and openly accessible).
- Natural record: One complete Cassini ISS NAC EDR image (.IMG): 1024 lines x 1024 samples of 12-bit DN (SUN_INTEGER big-endian, 2072-byte records with a 24-byte line prefix, image starting at record 4).
- Estimated samples: 360
- Estimated primary values: 377,000,000
- Estimated download bytes: 770,000,000
- Estimated primary bytes: 755,000,000
- Decode path: Discovery from each volume's index/index.tab (3057-byte fixed records; DATA_CONVERSION_TYPE at byte 209, INSTRUMENT_ID at 841, INST_CMPRS_TYPE at 979, TARGET_NAME at 1629, FILE_SPECIFICATION_NAME at 27), filtered to 12BIT + ISSNA + LOSSLESS + SATURN + 1024x1024. Take about 3 frames per volume, evenly spaced across COISS_2001-2116. curl the .IMG and .LBL. Stdlib Python reads RECORD_BYTES, ^IMAGE, LINE_PREFIX_BYTES and LINES/LINE_SAMPLES from the label. For each line, skip the 24-byte prefix, unpack '>1024h', check 0<=v<=4095, and write little-endian uint16.
- Novelty kind: new_content_same_modality
- Measurement type: raw_space_frame
- Instrument line: cassini_iss_nac_ccd_12bit
- Archive collection: nasa_pds_imaging_node
- Novelty evidence: The 8-bit sibling nasa_pds_cassini_iss_nac_lut8_raw_u8 uses only DATA_CONVERSION_TYPE=TABLE (on-board 12-to-8 LUT) frames from COISS_2050-2052. This candidate uses different source files, the 12BIT products (about 10% of the index rows: 50 of 500 sampled in COISS_2050, 50 of 500 in COISS_2010), across the whole mission. There is no 12-bit Cassini ISS in the local or downstream 16-bit lists. The 16-bit raw_space_frame members are VIMS, Mastcam-Z, IRIS, TRACE and SECCHI COR2.
- Homogeneity: One instrument (NAC), one conversion mode (12BIT), lossless only, full 1024x1024 summing only, one target class (TARGET_NAME=SATURN: disk, limb and ring scenes). SKY and star-field 12-bit frames are excluded because they are almost all near-bias DN (in the probe: 99% below 30 DN, zlib 6.1), a different regime that is also hollow at 16 bits. Gain mode can be pinned to 29 e-/DN for strictness.
- Risks: (1) Strict v2: raw planetary frames may sit near existing 16-bit raw-frame families (mastcamz_edr_detector_i16, cor2a, NIRCam ramps; bia dSTORM collided with NIRCam). The Saturn probe frame has zlib 2.1 and order-0 entropy 7.4 bits. (2) Width honesty: 12-bit DN in uint16; in the Saturn probe 18% of pixels exceed 255 (max 1166). Dim ring frames will use the upper byte less, so the builder should drop frames with under about 5% of values above 255. (3) Same instrument line as an accepted 8-bit recipe; this is new content but not a new modality. (4) Ring and limb scenes mix disk and dark sky, so a per-frame mode-share filter (as in the LUT8 recipe) is advisable.
- Probe evidence: Range GETs on index.tab for COISS_2010, 2050 and 2090 parsed with the label byte offsets: COISS_2010 had 27 NAC 12BIT lossless rows of 500 (23 Saturn), COISS_2050 had 50 of 500 (46 Saturn). Downloaded N1604900248_1.IMG (2,127,944 B, HTTP 200) and its .LBL: RECORD_BYTES 2072, ^IMAGE at record 4, LINE_PREFIX_BYTES 24, SAMPLE_BITS 16 SUN_INTEGER, DATA_CONVERSION_TYPE 12BIT, TARGET_DESC Saturn-Rings, gain 29 e-/DN. Decoded: min 23, max 1166, 480 distinct values, H 7.41 bits, zlib 2.10, 18.1% of values above 255. The SKY frame N1604739758_1 had 96% of values in 19-23 DN (excluded regime).

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_054152_872871.jsonl`).
