# LRO CRaTER (Cosmic Ray Telescope for the Effects of Radiation) Level-0 Primary Science: Per-Event Six-Detector Pulse-Height (PHA) Amplitudes of Galactic Cosmic Rays and Solar Particles in Lunar Orbit, Native 12-bit ADC Codes as UInt16

- Candidate id: `nasa_pds_lro_crater_pha_events_u16`
- Width: uint16
- Quantity: Pulse-height analyser outputs (ADC units, 0-4095) of the six silicon detectors D1..D6 (thin/thick pairs separated by tissue-equivalent plastic) for each penetrating-particle coincidence event, i.e. energy deposited per detector per event (lineal energy transfer).
- Source: https://pds-ppi.igpp.ucla.edu/data/LRO-L-CRAT-2-EDR-RAWDATA-V1.0/
- Resources: https://pds-ppi.igpp.ucla.edu/data/LRO-L-CRAT-2-EDR-RAWDATA-V1.0/DATA/, https://pds-ppi.igpp.ucla.edu/data/LRO-L-CRAT-2-EDR-RAWDATA-V1.0/DATA/2010/2010100/CRAT_L0_PRI_2010100_V01.DAT, https://pds-ppi.igpp.ucla.edu/data/LRO-L-CRAT-2-EDR-RAWDATA-V1.0/DATA/2010/2010100/CRAT_L0_PRI_2010100_V01.LBL, https://pds-ppi.igpp.ucla.edu/data/LRO-L-CRAT-2-EDR-RAWDATA-V1.0/LABEL/CRAT_L0_PRI.FMT
- License: NASA PDS public data (NASA SMD open scientific data policy); LRO is a NASA mission, archived anonymously at PDS PPI
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: It is Science Mission Directorate (SMD) policy, consistent with NASA and Federal policies, that information produced from SMD-funded scientific research activities be made publicly available.
- Natural record: One daily PDS product CRAT_L0_PRI_YYYYDDD_V01.DAT: ~3.5-5.7M events x 6 amplitudes (31-51 MB packed). Recommended bounded plan: ~40 days spaced evenly over the 1,282 available days (2009-2013), each a fixed-byte prefix (e.g. first 4 MB, cut at the last complete CCSDS packet), giving ~2.8M values per sample. Alternative: ~8-10 full days (larger samples, fewer of them).
- Estimated samples: 40
- Estimated primary values: 106,000,000
- Estimated download bytes: 160,000,000
- Estimated primary bytes: 213,000,000
- Decode path: Pure stdlib. Skip the 64-byte LRO header (label LROHDR). Loop over variable-length CCSDS packets: packet length = 7 + big-endian u16 at packet offset 4; check APID (u16 at offset 0 & 0x7FF) == 120. The 12-byte header is followed by up to 48 events of 9 bytes. For each event, int.from_bytes(9 bytes, 'big') and extract 6 consecutive 12-bit fields MSB-first (EVENTAMP1..6, MIN 0, MAX 4095 per CRAT_L0_PRI.FMT). Emit event-major [N_events x 6] little-endian uint16. Download via curl -r 0-(prefix-1) or full file. Validate: APID constant, lengths ≤444 bytes, all values ≤4095.
- Novelty kind: new_modality
- Measurement type: particle_detector_pulse_height
- Instrument line: LRO CRaTER six-element silicon detector / TEP cosmic-ray telescope
- Archive collection: nasa_pds_ppi_lro_crater
- Novelty evidence: novelty.py --url LRO-L-CRAT-2-EDR-RAWDATA-V1.0 --terms crater 'pulse height' 'cosmic ray telescope': no URL, registry, ledger or downstream match. The only term hit is mast_fuse_fuv_ttag_raw_pha_u8 (FUSE FUV photon-event pulse heights at 8 bits, a different instrument, physics and width). --type particle_detector_pulse_height: 0 members. The vocabulary has energetic_particle_flux (RBSP f64 calibrated flux) and space_plasma_particle_counts (FAST u8), but no per-event multi-detector silicon telescope PHA stream.
- Homogeneity: One instrument (CRaTER flight unit 2), one product type (L0 primary science), fixed 6-detector, 12-bit lattice per event. Days span solar minimum to rising activity, but unit and scale do not change. Thin (D1/D3/D5) and thick (D2/D4/D6) detectors have different gains and are interleaved per event as the natural event record; do not split days by detector.
- Risks: (1) Hollow-width risk: decoded amplitudes are mostly 0-3 (~51% zeros); only ~0.03-1.7% of values exceed 255 (thick detectors reach 4095). This is the genuine heavy-tailed native 12-bit ADC distribution, but the judge may question 16-bit honesty and zero dominance. (2) Byte-prefix sampling of day files must be justified as a bounded subset (BAM MAPQ prefix precedent); otherwise use fewer full days. (3) Output is ~1.33x the packed download (9 bytes -> 12 bytes per event). (4) Level-1 ASCII TAB (537 MB/day) has the same AMPL values; do not use it, as L0 is ~12x leaner.
- Probe evidence: Directory listing live: 2009 has 186 day directories, 2010 365, 2011 365, 2013 366 (2012 included). Day files are 51 MB (2009-200), 43 MB (2010-100), 36 MB (2011-150) and 31 MB (2013-100). Range GET on the 2013 file returned 206. Decoded a 64 KB prefix of 2010-100: 230 packets, all APID 120; length mix 444 (109), 138, 84, 48; 6,954 events. Per detector: D1 max 399, mean 1.7; D2 max 4095, mean 27.4, 1.7% >255; D3 max 534; D4 max 4095; D5 max 303; D6 max 4095. Overall zero fraction 0.506. Example events [0,111,1,0,0,0], [1,0,10,328,0,0].

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_075617_283860.jsonl`).
