# Juno Stellar Reference Unit (SRU) Radiation-Monitoring Raw Frames: Dark-Sky 512x512 Star-Tracker CCD Images Recording Penetrating Jovian Radiation Hits (bias about 510-590 DN plus sparse particle tracks up to about 25,000 DN), Native MSB Int16 FITS, One Frame per Sample, All 1,160 Frames of JNOSRU_0001 (Perijoves 36-74, 2021-2025), Int16

- Candidate id: `pds_rings_juno_sru_dark_sky_radiation_frame_dn_i16`
- Width: int16
- Quantity: Raw star-tracker CCD DN per pixel (OFFSET 0, SCALING_FACTOR 1.0). This is a dark-sky exposure in which the signal is penetrating energetic-particle hits on a flat bias floor. The frame border is fixed at 0 (2,044 pixels).
- Source: https://pds-rings.seti.org/holdings/volumes/JNOSRU_xxxx/JNOSRU_0001/
- Resources: https://pds-rings.seti.org/holdings/volumes/JNOSRU_xxxx/JNOSRU_0001/INDEX/INDEX.TAB, https://pds-rings.seti.org/holdings/volumes/JNOSRU_xxxx/JNOSRU_0001/DATA/SRU_EDR/JUPITER/, https://pds-rings.seti.org/holdings/volumes/JNOSRU_xxxx/JNOSRU_0001/DATA/SRU_EDR/JUPITER/ORBIT_42/SRU_1_2022142T180025_42_V01.FIT, https://pds-rings.seti.org/holdings/volumes/JNOSRU_xxxx/JNOSRU_0001/DATA/SRU_EDR/JUPITER/ORBIT_42/SRU_1_2022142T180025_42_V01.LBL
- License: LicenseRef-NASA-SMD-Open-Data (NASA Juno mission data archived by NASA PDS Ring-Moon Systems Node)
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: Mission data are released as soon as possible, and unrestricted mission software is developed openly.
- Natural record: One SRU EDR FITS frame (512x512 BITPIX 16 MSB integer image at byte offset 2880, per the label's ^IMAGE pointer), one radiation-monitoring dark-sky exposure.
- Estimated samples: 1,160
- Estimated primary values: 304,000,000
- Estimated download bytes: 615,000,000
- Estimated primary bytes: 608,000,000
- Decode path: Pure stdlib. Read INDEX.TAB rows whose FILE_SPECIFICATION_NAME contains SRU_EDR (1,160 rows), then fetch each .LBL and .FIT. Check the label: SAMPLE_BITS 16, SAMPLE_TYPE MSB_INTEGER, LINES = LINE_SAMPLES = 512, ^IMAGE at byte 2881, TARGET_NAME 'DARK SKY', RATIONALE_DESC 'Radiation'. Check the FITS header: BITPIX 16, NAXIS1/2 512, no BZERO/BSCALE (or 0/1). Unpack 262,144 '>h' values and write them as little-endian int16, unchanged. The .FIT file is 529,920 bytes.
- Novelty kind: new_modality
- Measurement type: star_tracker_radiation_hit_frame
- Instrument line: juno_sru
- Archive collection: pds_rings_jnosru
- Novelty evidence: novelty.py --terms 'stellar reference' jnosru jiram 'star tracker' 'star camera' returns no SRU, star-tracker or star-camera recipe, registry or ledger entry. The vocabulary has no star-tracker or radiation-hit-frame type; the nearest is jsoc_aia_lev1_171_spike_pixel_index_i32, which holds spike addresses, not frames. I grepped datasets/*/manifest.toml for JNOSRU with no hit. (novelty.py --url is broken for all URLs.)
- Homogeneity: Single instrument (Juno SRU-1), single product type (SRU EDR, 512x512 raw DN). Every sampled label is TARGET 'DARK SKY' with rationale 'Radiation'. Exposure varies (0.01 s about 45%, plus 0.1, 0.15, 0.2, 1, 1.3, 3 and 5 s); this changes hit density, not unit, scale or bias. If the judge wants one exposure, pin EXPOSURE_DURATION = 0.01 s (about 520 frames, about 136M values), which is still ample.
- Risks: (1) Strict v2 might match dark or bias detector families (downstream prebaseframes_u16, back_pnccd_frame_i16, nircam uncal ramps). The tight bias with sparse heavy-tailed hits (zlib 2.7-3.3 on quiet frames, 1.6 on a high-radiation frame with 31% of pixels hit) is distinctive but unproven. (2) Hit density spans about 0.1% to 31% of pixels between frames, so this is a varied regime inside one process. (3) SRU is a spacecraft engineering camera; rights rest on NASA mission data archived in PDS, the same basis as other accepted nasa_pds/pds_rings recipes.
- Probe evidence: INDEX.TAB (1,200 rows) lists 1,160 SRU_EDR products across ORBIT_36..74. Six whole frames were fetched (about 530 KB each). 0.01 s ORBIT_42: 0-1563, median about 552, 354 distinct, zlib 3.16. 0.01 s ORBIT_36: max 1517, 1.6% of pixels above median+50. 1 s ORBIT_49: max 1245. 0.01 s ORBIT_63: max 13,460, 31% above median+50, zlib 1.6. 1.3 s ORBIT_74: max 25,098, median 512. 0.2 s ORBIT_55: max 3645, zlib 3.25. 2,044 zero border pixels in every frame. 29 sampled labels (every 40th) are all TARGET 'DARK SKY'.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_16bit/scout.20261223_183923_567107.jsonl`).
