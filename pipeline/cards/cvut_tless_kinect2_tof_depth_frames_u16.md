# T-LESS v2 (CTU Prague, CC BY 4.0): Microsoft Kinect v2 Time-of-Flight Depth Frames of the 20 Cluttered Test Scenes of Texture-Less Industrial Objects (720x540, registered to the RGB frame), Native UInt16 Depth in 0.1 mm Units (depth_scale 0.1), Evenly Spaced Frames per Scene

- Candidate id: `cvut_tless_kinect2_tof_depth_frames_u16`
- Width: uint16
- Quantity: Per-pixel depth from a Kinect v2 continuous-wave time-of-flight RGB-D sensor, stored as native 16-bit PNG in 0.1 mm units (info.yml depth_scale: 0.1 for every image). 0 means no measurement. Probe values run 4,864-30,048 (0.49-3.0 m). Unlike structured-light Kinect v1 depth, which sits on a disparity-quantized lattice, this regime shows a x10 (1 mm) lattice with +/-1 rounding residues and heavy horizontal runs from registration onto the 720x540 RGB grid.
- Source: http://cmp.felk.cvut.cz/t-less/
- Resources: http://ptak.felk.cvut.cz/darwin/t-less/v2/, http://ptak.felk.cvut.cz/darwin/t-less/v2/t-less_v2_test_kinect_01.zip, http://ptak.felk.cvut.cz/darwin/t-less/v2/t-less_v2_test_kinect_20.zip, https://bop.felk.cvut.cz/datasets/
- License: CC BY 4.0
- License evidence: http://cmp.felk.cvut.cz/t-less/
- License quote: "Please cite the following paper if you use the dataset. This work is licensed under Creative Commons Attribution 4.0 International." (T-LESS project page). Also the HF mirror card bop-benchmark/tless: license cc-by-4.0.
- Natural record: One complete Kinect v2 depth frame, a 720x540 uint16 PNG, 388,800 values. These are the official per-view images of each test scene (504 views per scene, 20 scenes). Proposed scope: about 14 evenly spaced views per scene (280 frames, ~218 MB). Up to ~42 per scene stays under 1 GB.
- Estimated samples: 280
- Estimated primary values: 108,864,000
- Estimated download bytes: 35,000,000
- Estimated primary bytes: 217,728,000
- Decode path: For each of t-less_v2_test_kinect_01..20.zip (HTTP Range supported, 206 verified): fetch the 22-byte EOCD and the ~63 KB central directory, then range-fetch only the selected '<scene>/depth/NNNN.png' members (deflate, ~110 KB each), pinning offsets, sizes and CRC32. Inflate with zlib (-15). Decode 16-bit grayscale PNG with pure stdlib (zlib plus scanline unfilter, big-endian to little-endian; the decoder pattern is the same as tum_rgbd_depth_u16). Write little-endian uint16. Read depth_scale from '<scene>/info.yml' and require 0.1. Fallback if ranged fetches are not wanted: whole zips, 290-383 MB each, ~6.7 GB total.
- Novelty kind: new_source
- Measurement type: tof_depth_camera_frame
- Instrument line: microsoft_kinect_v2_tof_rgbd
- Archive collection: ptak.felk.cvut.cz/darwin/t-less/v2
- Novelty evidence: novelty.py --terms t-less tless 'kinect v2' 'time-of-flight depth' bop-benchmark gives no registry, ledger or downstream hits ('tless' only matches words like 'countless'). The only 16-bit depth-camera family is tum_rgbd_depth_u16 (Kinect v1 structured light, 1/5000 m units); downstream also lists a tum_rgbd family. This is a different sensor physics (ToF) and lattice. DIODE laser depth is f32. No depth_camera_frame or ToF type exists in the vocabulary.
- Homogeneity: Single sensor (one Kinect v2 unit), one registration (720x540, the same cam_K in every frame), one unit (0.1 mm, depth_scale constant), one scene family (tabletop clutter of the 30 T-LESS objects at 0.5-1.2 m). Only the test_kinect split is used; primesense and canon frames are excluded, as is train_kinect, which shows isolated objects on a turntable.
- Risks: Strict v2 overlap with tum_rgbd_depth_u16 is the main risk, since both are piecewise-smooth indoor depth maps with zero holes. The probe suggests a distinct regime: frame 01/0162 has 19.7% zeros, 1,326 distinct values, zlib 15.3x, 72% zero horizontal deltas, and nonzero deltas concentrated at multiples of ~10 (+/-10, +/-11, +/-20, +/-21), giving 2.26-bit delta entropy. That suggests a mm lattice stored x10 with interpolation runs. A judge may still call it new_content_same_modality. The x10 lattice means only ~1/10 of codes are used, but values reach 30,048, so it cannot fit 8 bits and the 0.1 mm scale is the source's own stored unit. The host is plain HTTP on an academic server.
- Probe evidence: Directory listing at ptak.felk.cvut.cz/darwin/t-less/v2/ shows t-less_v2_test_kinect_01..20.zip. Content-length of kinect_01: 292,421,748 (05: 303,010,883; 12: 382,909,359; 20: 376,514,044). EOCD: 1,012 entries, central directory 62,716 bytes at offset 292,359,010; 505 rgb plus 505 depth entries (504 frames each plus a dir entry), info.yml, gt.yml; depth members total 58.9 MB compressed. Range-fetched one member (01/depth/0162.png, 109,241 bytes deflate): 16-bit grayscale PNG 720x540, zero fraction 0.197, nonzero range 4,864-30,048, top values around 7,400-7,460. info.yml: cam_K fx 1076.7, depth_scale {0.1} for all entries.

Proposed by the autocollect scout on 2026-12-19 (transcript `.data/pipeline/logs/scout_16bit/scout.20261219_172723_454709.jsonl`).
