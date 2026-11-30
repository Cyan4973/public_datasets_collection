# Juno Gravity Science DSN Radio Science Receiver (RSR) Open-Loop X-Band Carrier Recordings: 1-ksps 16-bit Complex Baseband I/Q Samples (PDS JNO-J-RSS-1-OCRU), Native Int16

- Candidate id: `nasa_pds_juno_gravity_dsn_rsr_openloop_iq_i16`
- Width: int16
- Quantity: Digitized open-loop downconverted spacecraft carrier signal (in-phase and quadrature ADC samples, 16-bit resolution, 1000 complex samples/s) recorded by the NASA Deep Space Network Radio Science Receiver during Juno cruise and Jupiter gravity passes
- Source: https://atmos.nmsu.edu/PDS/data/jnogrv_0001/DATA/RSR/
- Resources: https://atmos.nmsu.edu/PDS/data/jnogrv_0001/DATA/RSR/GRV_OCRU_2015041_0412X25X25001KV01.RSR, https://atmos.nmsu.edu/PDS/data/jnogrv_0001/DATA/RSR/GRV_OCRU_2015041_0412X25X25001KV01.LBL, https://atmos.nmsu.edu/PDS/data/jnogrv_1001/DATA/RSR/
- License: CC0-1.0 (NASA Science Data license for NASA-led mission data; Juno is a NASA New Frontiers mission, RSR products produced by NASA DSN/JPL)
- License evidence: https://science.data.nasa.gov/about/license
- License quote: Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data.
- Natural record: One PDS RSR product = one DSN pass and one RSR subchannel (fixed-length 4260-byte SFDU rows, one per second; 260-byte ancillary header plus 1000 32-bit sample words = 1000 interleaved int16 I/Q pairs). Typical file 47-146 MB (~6-9.5 h).
- Estimated samples: 10
- Estimated primary values: 395,000,000
- Estimated download bytes: 845,000,000
- Estimated primary bytes: 790,000,000
- Decode path: curl the whole .RSR plus .LBL. Parse the PDS3 label for ROW_BYTES=4260, ROWS and MD5_CHECKSUM, and verify the MD5. For each row require bytes 0-3 == 'NJPL', SAMPLE RESOLUTION (offset 68) == 16 and SAMPLE RATE (offsets 70-71, MSB uint16, ksps) == 1. Unpack the 4000-byte sample block as 2000 big-endian int16 values (I/Q order pinned from JPL D-16765 and the label SAMPLE WORDS description) and write them as little-endian int16 in record order, one sample per file. Select ~10 whole X-band-downlink 1 ksps/16-bit files from jnogrv_0001 (16 X-down cruise files) and jnogrv_1001 (439 RSR files), keeping the primary total under ~800 MB.
- Novelty kind: new_modality
- Measurement type: radio_science_open_loop_iq
- Instrument line: dsn_radio_science_receiver
- Archive collection: nasa_pds_atmospheres_juno_gravity
- Novelty evidence: novelty.py --url .../jnogrv_0001/DATA/RSR/ --terms 'radio science' rsr open-loop juno: no RSR/open-loop recipe. Matches are only the same host (InSight APSS, Cassini CIRS staging) and the 64-bit Cassini CORSS ring-occultation profile (derived optical depth, not raw receiver samples). --type radio_science_open_loop_iq --archive atmos.nmsu.edu gives 0/0. Nearest type rf_iq_baseband holds Crab giant-pulse SDR ci16 and NB-IoT ci16 (noise-like / modulated). The RSR is a near-pure high-SNR carrier phasor with slowly drifting residual Doppler (constant envelope, rms ~13,000 of a ±32767 range).
- Homogeneity: One receiver type (DSN RSR), one spacecraft carrier (Juno), X-band downlink only, 1 ksps and 16-bit resolution only. Exclude Ka-band downlink files and any 8-bit or other-rate subchannels (enforced per row). Whole files, never split.
- Risks: Few, large natural records (~10 files of 50-130 MB) because of the 1 GB cap. The builder may prefer the smaller passes (34-75 MB) to reach ~12-15 samples. I/Q ordering inside the 32-bit word must be confirmed from the SIS. Per-row rate and resolution must be enforced. Loss-of-signal noise segments are genuine and should be kept. zlsim could match the interleaved IQ to another ci16 family; this is untested. atmos.nmsu.edu listings are slow.
- Probe evidence: Label GRV_OCRU_2015041_0412X25X25001KV01.LBL: RECORD_BYTES=4260, FILE_RECORDS=32879, DATA_SET_ID JNO-J-RSS-1-OCRU-V1.0, DSN_RSR, SAMPLE RESOLUTION at byte 69, SAMPLE RATE at bytes 71-72, SAMPLE WORDS 1000 x 4 bytes at byte 261. A 42.6 KB range GET (10 rows) gave res=16 and rate=1 on every row; int16 values from -26595 to 28533, rms ~12900-13200, smooth rotating-phasor sequences. The jnogrv_0001 RSR listing has 32 files of 34-146 MB (16 X-downlink); the jnogrv_1001 RSR listing has 439 RSR links.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_092008_285817.jsonl`).
