# Bolin Centre ARTofMELT 2023 (Arctic Ocean, Fram Strait pack ice): Rockland VMP250-IR Vertical Microstructure Profiler Raw Ocean-Turbulence Shear-Probe Signals (sh1/sh2, 512 Hz), Native Int16 ADC Codes from ODAS .p Files

- Candidate id: `bolin_artofmelt_vmp250_shear_probe_i16`
- Width: int16
- Quantity: Airfoil shear-probe voltage (pre-emphasised du/dz velocity-shear signal) of ocean turbulence microstructure, raw 16-bit ADC counts. Channels sh1 and sh2 (setup.cfg channel ids 8 and 9), sampled at 512 Hz during free-fall casts and fixed-depth hangs under sea ice.
- Source: https://bolin.su.se/data/oden-artofmelt-2023-vmp-raw
- Resources: https://bolin.su.se/data/s3/upload-next/next-s3-uploads/ee50b09e-e4ac-4a95-8d02-520d3a59eb52/AOM23_VMP_raw.zip, https://doi.org/10.17043/oden-artofmelt-2023-vmp-raw-1
- License: CC-BY-4.0
- License evidence: https://bolin.su.se/data/oden-artofmelt-2023-vmp-raw
- License quote: Publisher Bolin Centre Database License Creative Commons Attribution 4.0 International License (CC BY 4.0)
- Natural record: One deployment raw file data_NNNN.p (one VMP deployment of 1-4 casts, or an overnight hang), one shear-probe channel per sample: 25 deployment files x 2 probes = 50 samples (or 25 two-probe samples). Exclude bench-test-files/ (8 files) and the duplicate 'data_0031 (2).p'.
- Estimated samples: 50
- Estimated primary values: 156,926,976
- Estimated download bytes: 900,947,375
- Estimated primary bytes: 313,853,952
- Decode path: The zip central directory (102 entries, offset 947905955 in the 947,917,997-byte zip; Range supported) gives each member's local-header offset. Fetch the 25 deployment members with curl -r (deflate, method 8) and inflate with zlib.decompressobj(-15). ODAS .p is big-endian (header word 64 = 2). The first record is a 128-byte header (64 BE uint16; word 12 = setup.cfg length 9645, word 18 = header size 128, word 19 = record size 10368) followed by the ASCII setup.cfg. Parse its [matrix] (here 8 rows x 10 columns, each row r0 r1 1 2 5 7 8 9 52 53) and its [channel] id/name pairs to locate sh1 (id 8) and sh2 (id 9). Each later record is a 128-byte header + (record_size-128)/2 BE int16 words of repeated matrix scans: sh1 = column 6 and sh2 = column 7 of every 10-word row, 512 samples per channel per 1-s record. Parse the matrix per file. Validated on a real 4.39 MB prefix of data_0020.p: 422 records; sh1 -27600..25804 (sd 1046), sh2 -21262..21736. Pure stdlib (struct, zlib, array).
- Novelty kind: new_modality
- Measurement type: ocean_microstructure_shear
- Instrument line: Rockland Scientific VMP250-IR vertical microstructure profiler, airfoil shear probes (ODAS 16-bit)
- Archive collection: bolin.su.se/data (Bolin Centre Database, ARTofMELT 2023)
- Novelty evidence: novelty.py --url (Bolin landing page): no URL matches. --terms microstructure shear VMP Rockland: no recipe, registry, ledger or downstream matches (only unrelated 'shear' hits in a pdebench CFD and the GIA stress family). --type ocean_microstructure_shear --archive bolin_centre_database: 0 and 0. The vocabulary has no turbulence-microstructure type at any width. Local zlsim pre-check on decoded sh1+sh2: nearest percentile feature distance 0.0555 (aind_bci_2p_scanimage_trials_i16), then 0.0584 (openhrf ULM IQ). Own greedy zli compressor 1.9595 on held-out sh2 vs neighbours aind 1.7622, openhrf 1.7462, hyg 1.6966: about 10% loss, against a gate that needs loss <=3% AND distance <=0.05.
- Homogeneity: One instrument setup (VMP250-IR), one quantity (airfoil shear-probe du/dz signal; same probe type and electronics for sh1 and sh2), one fast-channel rate (512 Hz), one cruise (May-June 2023). Keep only the two shear channels; never mix in thermistor, accelerometer, CT, pressure or optical channels. The overnight hang files (data_0012-0014, 220-260 m) are the same sensor and units.
- Risks: Feature distance 0.0555 is just above 0.05 (one cast prefix, including near-surface data); the compression margin (~10%) is comfortable. Download is ~901 MB if members are range-fetched (whole zip 948 MB); a smaller cap needs a coherent deployment subset. The matrix may change in late-cruise files (second FP07), so parse each file's [matrix]. Surface and handling segments are part of each natural record.
- Probe evidence: HEAD on the zip: 200, Content-Length 947917997, accept-ranges bytes. A Range GET of the last 200 KB parsed the central directory: 34 .p files, 1,666,448,875 bytes uncompressed. Range-fetched and inflated bench data_0032.p to read the header and channel table (8 = sh1, 9 = sh2, type shear). Range-fetched 3 MB of data_0020.p, inflated 4.39 MB and decoded 422 records. Total ~3.6 MB.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_114926_684079.jsonl`).
