# nasa_pds_juno_asc_raw_star_tracker_frames_u8

- **Status:** rejected
- **Date:** 2026-12-01
- **Source:** NASA PDS PPI, JNO-J-ASC-2-IMG-V1.0 (volume JNOASC_0000, published 2026-11-17), https://pds-ppi.igpp.ucla.edu/data/JNO-J-ASC-2-IMG-V1.0/
- **License:** NASA SMD open-data policy. AAREADME only asks users to acknowledge the PDS and the PIs. Not a blocker.
- **What was tried:** Full recipe for 591 of 704 frames at the nominal ~0.125 s exposure (0.124160 / 0.125087 s), 580×752 uint8 each, 257,770,560 bytes. The rest were excluded by exposure. Download 261,899,984 B in 2,416 s, every product pinned by size and MD5. build.sh, verify.sh (independent byte compare) and gate.py all passed.
- **Why it failed:** zlsim gate on the full build: WEAK, redundant.
  - Match: downstream/local nicer_rawx_u8 at distance 0.0418, compression loss 0.0008.
  - Nearest: material_roughness_u8 at 0.0395 (loss 0.12).
  - The 24-frame pre-check (nearest 0.109) was not representative. From PJ36 the CCDs lost light sensitivity (VOLSIS-ADDENDUM1), so 580 of 591 frames are a readout noise floor (mode ~14–16 DN, frame mode share ~0.215) with streaks and particle hits, the same kind of low-entropy u8 as NICER RAWX/RAWY.
- **Notable frames:** PJ046 2022310T214330 CHUD is 74% DN 0 with 109k saturated pixels. Three other frames are heavily saturated.
- **Lesson:** run the zlsim pre-check on a sample proportional to the population classes (here the PLSS-S/B/U classes dominate), not a small spread sample.
- **Retry condition:** Only if the PDS archives a large population (hundreds) of frames that see stars, e.g. a pre-PJ36 / cruise ASC image set, or if zlsim baselines change so that nicer_rawx_u8 and material_roughness_u8 no longer cover this material.
