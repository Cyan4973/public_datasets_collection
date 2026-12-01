# EMPIAR-13137 Cryo-Electron Ptychography of the T20S Proteasome: EMPAD Pixel-Array-Detector 4D-STEM Diffraction Frames (128x128, background-subtracted), Native Float32 Raw

- Candidate id: `empiar_13137_empad_ptychography_diffraction_f32`
- Width: float32
- Quantity: Per-pixel electron signal (background-subtracted detector ADU) of convergent-beam diffraction patterns, recorded by a Thermo Fisher EMPAD hybrid pixel-array detector at each probe position of a 300x300 STEM raster (3.69 mrad convergence, 2700 mm camera length). Bright-field disk values reach ~800-2000; the dark field holds noise around 0, with negative values.
- Source: https://www.ebi.ac.uk/empiar/EMPIAR-13137/
- Resources: https://ftp.ebi.ac.uk/empiar/world_availability/13137/data/session1/241028_ptycho/, https://ftp.ebi.ac.uk/empiar/world_availability/13137/data/session1/241028_ptycho/01_450kx_S11G6_2700mm_300x300_uf1000nm_3.69mrad/scan_x300_y300.raw, https://ftp.ebi.ac.uk/empiar/world_availability/13137/data/session1/241028_ptycho/01_450kx_S11G6_2700mm_300x300_uf1000nm_3.69mrad/acquisition_7.xml, https://www.ebi.ac.uk/empiar/api/entry/EMPIAR-13137/
- License: CC0-1.0
- License evidence: https://www.ebi.ac.uk/empiar/faq
- License quote: "All data in EMPIAR is freely and publicly available to the global community under the CC0 license" (EMPIAR FAQ; the same sentence is checked by the accepted empiar_10017_falcon_integrated_micrograph_f32 download.sh).
- Natural record: One EMPAD detector frame: the 128x128 float32 diffraction pattern at one probe position. The raw stores each frame as 128x130; the last two rows are per-frame metadata or counters (values up to ~4.29e9) and must be dropped or kept as auxiliary. Frames are contiguous in scan_x300_y300.raw (90,000 frames x 66,560 B = 5.99 GB per scan).
- Estimated samples: 12,000
- Estimated primary values: 196,608,000
- Estimated download bytes: 800,000,000
- Estimated primary bytes: 786,432,000
- Decode path: Per selected scan directory, use curl -r to fetch a contiguous byte range of whole frames (e.g. frames 0..1199 = bytes 0..79,871,999, i.e. 4 raster rows) from scan_x300_y300.raw, plus the small acquisition XML (scan size, exposure, background reference). In stdlib Python, use array('f') little-endian; reshape each 16,640-value frame as 130 rows x 128; emit rows 0-127 as the primary 16,384-value sample and rows 128-129 as auxiliary. Check the remote file size equals 300*300*66,560.
- Novelty kind: new_modality
- Measurement type: electron_ptychography_diffraction_frame
- Instrument line: thermo_fisher_empad_pixel_array_detector
- Archive collection: empiar
- Novelty evidence: novelty.py --url for the EMPIAR-13137 tree matches only other EMPIAR entries (10017 Falcon micrographs f32, 10318 MicroED u16, 10511 K2 counting u8, SBF-SEM u8/u16), all different detectors and modalities. --terms empad ptychography 4d-stem gives no recipe, registry, ledger or downstream hits. --type electron_ptychography_diffraction_frame and --archive empiar have no members under that type. Existing spot_diffraction members are MicroED/X-ray Bragg-spot frames at u16 from integrating/counting cameras, not background-subtracted float PAD convergent-beam patterns.
- Homogeneity: One instrument (EMPAD, 128x128 PAD, float32 background-subtracted raw), one specimen (T20S proteasome cryo sample), one scan geometry (300x300, 3.69 mrad, 2700 mm, 1000 nm underfocus) and one software version across the session1 scans. Use the 320kx/450kx scans in session1/241028_ptycho (and sibling dates if identical), which share these settings; check the directory-name pattern and the raw file size per scan. Do not mix in session2 if its convergence angle or camera length differs.
- Risks: (1) Byte novelty is moderate. The dark-field region is Gaussian-like float noise around 0 (p50 ~0.8), which could look like the existing f32 TEM micrograph or noise families; the bright-field disk and sharp disk edge are the distinctive part. (2) The recipe takes a bounded contiguous subset of frames from very large scan files, so frames are the natural sample; this must be stated clearly and not counted as sharding. (3) The metadata rows must be excluded from primary. (4) 1.8 TB entry: pin byte ranges and sizes, and use curl -C - with speed limits.
- Probe evidence: EMPIAR API: EMPIAR-13137 'Cryo electron ptychography of the Thermoplasma acidophilum 20S proteasome', released 2025-12-22, 1.8 TB, imagesets 'Diffraction images' (32 BIT FLOAT, 222 + 166 items). The directory listing is live, showing per-scan folders with scan_x300_y300.raw at 5.6G plus acquisition_7.xml (EMPAD software 1.2.2, background image reference, exposure_time 1). A range GET (bytes 0-266,239, HTTP 206) decoded as 4 frames of 128x130 LE float32. Frame stats: min ~-11 to -12, p50 0.71-0.86, p99 ~800-850, max 1,590-1,997. The metadata rows reach 4.29e9 (counters). No frame value is integral, so these are true floats rather than integer codes.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_180534_390386.jsonl`).
