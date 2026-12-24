# LCROSS (Lunar CRater Observation and Sensing Satellite, NASA Ames 2009) Near-Infrared Camera 1 Raw Frames (PDS LCROSS-E/L-NIR1-2-RAW-V1.0, LCRO_0001): Native UInt8 Digitized Analog-Video DN, 720x486 Uncompressed MSB Image as Stored, One Frame per Sample, Every 2nd of the 1,941 Non-Test NIR1 RAW Frames of the Swingby, Earth-Look, MIR-Look, Pre-Impact and Impact Phases (2009-06-23..2009-10-09), UInt8

- Candidate id: `nasa_pds_lcross_nir1_raw_video_frames_u8`
- Width: uint8
- Quantity: Raw NIR camera detector DN of the LCROSS shepherding spacecraft's NTSC-format InGaAs near-infrared camera, digitized to 8 bits: lunar surface, Earth and dark sky during the descent to the Cabeus impact
- Source: https://planetarydata.jpl.nasa.gov/img/data/lcross/LCRO_0001/
- Resources: https://planetarydata.jpl.nasa.gov/img/data/lcross/LCRO_0001/INDEX/NIR1_RAW_INDEX.TAB, https://planetarydata.jpl.nasa.gov/img/data/lcross/LCRO_0001/DATA/20091009104100_PREIMPACT/NIR1/RAW/LCROSS_NIR1_RAW_20091009104139853.IMG, https://planetarydata.jpl.nasa.gov/img/data/lcross/LCRO_0001/DATA/20091009104100_PREIMPACT/NIR1/RAW/LCROSS_NIR1_RAW_20091009104139853.LBL
- License: NASA SMD Open Scientific Data Policy (public NASA PDS mission data; US Government work)
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: NASA SMD policy: information produced from SMD-funded scientific research is held as a public trust, made publicly available, and openly shared; mission data are released as soon as possible. This is the same evidence the accepted NASA PDS imaging recipes use. LCRO_0001 is a NASA PDS Imaging Node archive volume served anonymously over HTTPS.
- Natural record: One complete NIR1 RAW frame: 486 lines x 720 samples = 349,920 uint8 DN
- Estimated samples: 970
- Estimated primary values: 339,422,400
- Estimated download bytes: 340,000,000
- Estimated primary bytes: 339,422,400
- Decode path: curl INDEX/NIR1_RAW_INDEX.TAB (CSV: PATH_NAME, FILE_NAME and a description column marking TEST_IMAGE). Drop the 46 QUICKLOOK/TEST_IMAGE rows, take every 2nd remaining row, and curl the .IMG (detached label; RECORD_BYTES 720, LINES 486, LINE_SAMPLES 720, SAMPLE_BITS 8, MSB_UNSIGNED_INTEGER). The bytes are the raster as is, so this is pure stdlib. Check that every file is exactly 349,920 bytes and that the label keywords match.
- Novelty kind: new_source
- Measurement type: raw_space_frame
- Instrument line: LCROSS shepherding spacecraft Near-Infrared Camera 1 (analog NTSC video, digitized 8-bit)
- Archive collection: NASA PDS Imaging Node LCROSS archive (LCRO_0001)
- Novelty evidence: novelty.py --terms lcross returned no recipe, registry row or ledger row, and nothing in datasets/, staging/ or the ledger references the /lcross/ host path. LCROSS (an impactor-shepherding spacecraft with analog-video NIR cameras) is a mission absent from the corpus. My strict_v2 feature pre-screen on 3 frames from the pre-impact descent gave nearest fdist 0.228 (pangaea KCC LASM ice microstructure u8), then 0.267 JunoCam and 0.285 tr_ood vg2_issn. All are above the 0.15 clone threshold.
- Homogeneity: One camera (NIR1), one digitizer and format (720x486 8-bit video frames), one RAW processing level. The NIR2 sibling camera and the VIS camera are excluded (symmetric siblings), as are the 16-bit MIR thermal cameras and all CAL products. Scene content runs from saturated near-limb frames to dark noisy lunar-shadow frames within the same regime.
- Risks: Some frames are nearly saturated (one probe frame was 97% DN 255, xz 85x). The Strict v2 median over 12 files will mix bright and dark frames. The total population is small (1,987 frames, about 695 MB), so taking every 2nd frame is near-whole-population, not floor-gaming. d_bf/c_top3 not measured. Video interlace/field structure may make it look like generic video luma (video_luma_y_u8 at fdist 0.345).
- Probe evidence: A one-byte range GET with -L on LCROSS_NIR1_RAW_20091009104139853.IMG returned 206 (content-length 349,920, last-modified 2010-06-09). Label: RECORD_BYTES 720, LINES 486, LINE_SAMPLES 720, SAMPLE_BITS 8, MSB_UNSIGNED_INTEGER, INSTRUMENT_NAME 'NEAR INFRARED CAMERA 1'. NIR1_RAW_INDEX.TAB has 1,987 rows: PREIMPACT 1195, SWINGBY 323, IMPACT 228, MIRLOOK 70, EARTHLOOK2 70, EARTHLOOK1 55, QUICKLOOK 46. Frame probes: H0 6.55/6.71/6.94 bits, 209-219 codes, xz 2.5-4.0x. MIR1 frames are 16-bit 160x120 and are excluded.

Proposed by the autocollect scout on 2026-12-24 (transcript `.data/pipeline/logs/scout_8bit/scout.20261224_013434_320186.jsonl`).
