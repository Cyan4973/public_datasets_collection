# BCO-DMO 718403 MAGI 2015 (CC BY 4.0): Raw In-Line Digital Holograms of Marine Particles from a Sequoia LISST-Holo Submersible Holographic Camera Towed behind the Wave Glider AUV 'Honey Badger' in the North Pacific Gyre. Native 8-bit PGM (P5, 1600x1200, maxval 255) laser-interference intensity. One complete hologram frame per sample, every 40th member of RAW.zip in stored order (about 229 of 9,142 frames, spanning the 6-hourly 15-frame bursts). UInt8

- Candidate id: `bcodmo_magi_lisst_holo_inline_holograms_u8`
- Width: uint8
- Quantity: Raw camera intensity (8-bit DN) of the in-line hologram formed by a collimated 658 nm laser beam crossing the open-water sample volume: interference rings and fringes from particles, diatom chains (Hemiaulus, Rhizosolenia) and aggregates over a speckled background. The holograms are not reconstructed.
- Source: https://www.bco-dmo.org/dataset/718403
- Resources: https://datadocs.bco-dmo.org/dataset/718403/file/8XB0xvMuYp2MM4/RAW.zip, https://datadocs.bco-dmo.org/dataset/718403/file/LAAGO7Vtm4rZ0p/holo.csv, https://www.bco-dmo.org/dataset/718403.md
- License: CC BY 4.0
- License evidence: https://www.bco-dmo.org/dataset/718403.md
- License quote: - **License:** Creative Commons Attribution 4.0 (https://creativecommons.org/licenses/by/4.0/) ... [RAW Holographic Images](.../RAW.zip) (11.41 GB) — Raw holograms stored in .pgm format
- Natural record: One raw hologram frame, i.e. one .pgm zip member (004-NNNN.pgm): 1600x1200 = 1,920,000 uint8 values, row-major. The member is 1,922,065 bytes: a 17-byte 'P5\n1600 1200 255\n' header, the pixel block, and a 2,048-byte instrument trailer that must be dropped.
- Estimated samples: 229
- Estimated primary values: 439,680,000
- Estimated download bytes: 310,000,000
- Estimated primary bytes: 439,680,000
- Decode path: curl -L follows the bco-dmo 307 redirect to a presigned S3 URL; ranged GETs return 206 (verified). (1) Fetch the zip tail (ZIP64 EOCD) and the 930,698-byte central directory at offset 12,255,454,910 (file size 12,256,385,706), giving 9,142 .pgm entries, all deflate (method 8), each with its local-header offset and compressed size (median 1.34 MB). (2) For each selected member, range-GET the local header plus the compressed bytes, then inflate with zlib.decompressobj(-15). (3) Parse the PGM P5 header, take exactly 1600*1200 bytes, and check that the remaining 2,048 bytes are the trailer. Pure stdlib (struct, zlib).
- Novelty kind: new_source
- Measurement type: digital_hologram
- Instrument line: sequoia_lisst_holo_submersible_holographic_camera
- Archive collection: bco_dmo
- Novelty evidence: novelty.py --terms hologram holographic bco-dmo lisst: no URL or archive match. BCO-DMO has never been used (novelty.py --archive bco_dmo returns 0). The only hologram family is zenodo_offaxis_dhm_holograms_u8 / downstream dhm_offaxis_hologram_u8, an off-axis lab DHM of nanoparticles with a strong periodic carrier fringe. This is an in-line (Gabor) oceanographic field holocamera of natural plankton and aggregates with no carrier, so the instrument, optics, scene and statistics all differ. No registry rejections for this source.
- Homogeneity: One instrument (a single LISST-Holo unit), one deployment (004, MAGI 2015, North Pacific gyre), one acquisition mode (1600x1200, 8-bit), and identical member size for all 9,142 frames (1,922,065 bytes, verified from the central directory). Single grayscale component, no RGB or interleave. Evenly spaced members (every 40th) avoid near-duplicate frames from the same 5-second burst.
- Risks: (a) Strict v2: the first decoded row segment is a mid-grey speckle field (values 66-165, mode about 105, deflate about 1.43x). It could land near another noisy 8-bit camera family or the off-axis DHM holograms; the builder should run the gate early on 3-4 frames. (b) The 2,048-byte trailer must be stripped, not emitted. (c) The presigned S3 redirect expires after 3600 s, so download.sh should re-resolve the bco-dmo URL for each member or batch rather than cache the signed URL. (d) Some frames may be near-blank, for example at the surface; the builder may want a degenerate-frame check, applied before or as a pinned selection rule, not after the fact.
- Probe evidence: 2026-12-23: a 1-byte ranged GET via the redirect returned 206. Suffix range: Content-Range bytes .../12256385706. ZIP64 EOCD gives 9,142 entries, CD size 930,698, CD offset 12,255,454,910. The parsed CD has 9,142 .pgm entries, all method 8, all 1,922,065 bytes uncompressed, compressed median 1,339,501, total uncompressed 17.57 GB. The first 8 KB of member 004-0197.pgm inflated to the header 'P5\n1600 1200 255\n' and pixels in the range 66-165. The license line on the dataset page is CC BY 4.0.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_8bit/scout.20261223_182812_972457.jsonl`).
