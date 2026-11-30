# PhysioNet OLST Multimodal Fall-Risk Dataset (MIT, v1.0): 24 GHz FMCW Radar Processed Range-Doppler Map Cubes (zoomed_RDM_cube, dB) Float64

- Candidate id: `physionet_olst_fmcw_radar_range_doppler_db_f64`
- Width: float64
- Quantity: Log-magnitude (dB) range-Doppler power of a 24 GHz FMCW radar observing a person performing the clinical One-Legged Stand Test: 25 range bins x 77 Doppler bins x 1000 frames (about 27.6 frames/s), all values distinct, range about -37 to 108 dB
- Source: https://physionet.org/content/olst-mocap-forceplate-radar/1.0/
- Resources: https://physionet.org/files/olst-mocap-forceplate-radar/1.0/Processed/Radar_RDMs/, https://physionet.org/files/olst-mocap-forceplate-radar/1.0/SHA256SUMS.txt, https://physionet.org/files/olst-mocap-forceplate-radar/1.0/Processed/Radar_RDMs/01_MNTRL_RR_V1.mat
- License: CC BY 4.0
- License evidence: https://physionet.org/content/olst-mocap-forceplate-radar/1.0/
- License quote: PhysioNet project page: "License Creative Commons Attribution 4.0 International Public License" (Access Policy: Anyone can access the files, as long as they conform to the terms of the specified license.)
- Natural record: One radar capture .mat file (one OLST attempt of one participant: pose, side, repeat version), variable zoomed_RDM_cube double [25,77,1000] = 1,925,000 values (15.4 MB f64). All 345 files are about 14.39 MB (fixed 1000-frame crop).
- Estimated samples: 32
- Estimated primary values: 61,600,000
- Estimated download bytes: 460,000,000
- Estimated primary bytes: 493,000,000
- Decode path: MATLAB 5.0 MAT (not v7.3), miCOMPRESSED (zlib) elements -> zlib.decompress -> miMATRIX: class mxDOUBLE, dims (25,77,1000), real part stored as miDOUBLE (type 9) -> copy raw little-endian bytes in MATLAB column-major order. Axes doppler_axis (512) and range_axis (1024) plus index vectors are auxiliary. Pure-stdlib MAT5 reader already exists in repo (kollmeyer_mat.py, lumo_mat.py); verified with a throwaway parser on file 01_MNTRL_RR_V1.mat.
- Novelty kind: new_modality
- Measurement type: radar_range_doppler_map
- Instrument line: 24 GHz FMCW radar (MIT OLST fall-risk study), processed range-Doppler maps
- Archive collection: physionet_olst_mocap_forceplate_radar
- Novelty evidence: novelty.py --type radar_range_doppler_map --archive physionet: 0. No URL match beyond the shared physionet host (19 recipes, all WFDB/biosignal or EIT). Term 'fmcw' hits zenodo_m3d_iwr6843_radar_adc_i16 (raw int16 IF ADC, 60 GHz TI, 16-bit) and boreas FMCW lidar f32. A processed float64 dB range-Doppler product is a different quantity, process and width. 'olst' hits only an unrelated staging guitar c3d. Nothing at 64 bits in the vocabulary is a radar product.
- Homogeneity: One radar (24 GHz FMCW, about 27.6 Hz frames), one processing chain and crop (25x77x1000 dB cube), one task family (OLST variants: MNTRL/MNTRR/TRLGL/TRLGR poses). Take one capture per participant (V1 of the first pose file), or a fixed pose/side subset, to stay under the cap; all share unit and scale. Do not add the MOCAP or force-plate modalities (separate materials).
- Risks: 345 files x 15.4 MB = 5.3 GB of f64 exceeds the 1 GB cap, so a deterministic subset is needed (about 32 participants x 1 capture, about 0.49 GB). Processed (cropped, log-magnitude) product: derived but a stable published artifact. Full-mantissa smooth dB fields could still be judged compression-equivalent to an existing full-entropy f64 family by zlsim (the iEEG/dff/chgcar rejections), but dB log-power with speckle-like Doppler structure has no close analogue at 64 bits. Participant ID numbering is sparse (01..55 for 32 participants); pin the filenames and SHA256 from SHA256SUMS.txt.
- Probe evidence: Radar_RDMs listing has 345 .mat files; HEAD on 9 files spread across participants gives 14,384,436 to 14,398,299 B; SHA256SUMS.txt lists 345 Radar_RDMs entries. Downloaded 01_MNTRL_RR_V1.mat (14.39 MB, header 'MATLAB 5.0 MAT-file, Platform: MACI64, Created on: Mon Mar 10 2025'). Variables: doppler_axis double(1,512), doppler_idx double(1,77) stored uint16, range_axis double(1,1024), range_idx double(1,25) stored uint8, zoomed_RDM_cube double(25,77,1000) stored miDOUBLE, n=1,925,000, distinct=1,925,000, min -36.6, max 108.1, zero count 0.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_011514_846724.jsonl`).
