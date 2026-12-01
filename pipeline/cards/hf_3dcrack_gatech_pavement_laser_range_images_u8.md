# 3DCrack (Georgia Tech SCI Group, CC BY 4.0): 3D Line-Laser Pavement-Survey Range (Depth) Images of Georgia Roadway Surfaces, ~4 mm/pixel, 512x624, Native 8-bit PNG, One Sample per Range Image, UInt8

- Candidate id: `hf_3dcrack_gatech_pavement_laser_range_images_u8`
- Width: uint8
- Quantity: Pavement surface range (relative depth/height) in 8-bit levels, measured by a vehicle-mounted 3D line-laser pavement imaging system. Each image is about 2.0 m x 2.5 m of road surface at about 4 mm/pixel. It holds the macrotexture of the aggregate, crack grooves, joints and wheel-path relief.
- Source: https://huggingface.co/datasets/THiNK327/3DCrack
- Resources: https://huggingface.co/datasets/THiNK327/3DCrack/resolve/main/raw/3DCrack_v1.zip, https://huggingface.co/datasets/THiNK327/3DCrack/resolve/main/README.md, https://doi.org/10.21227/2etq-xh36
- License: CC-BY-4.0
- License evidence: https://huggingface.co/datasets/THiNK327/3DCrack
- License quote: ## License [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/). Copyright (C) 2026 The Authors. (HF card metadata: license: cc-by-4.0)
- Natural record: One pavement range image (3DCrack_v1/{Train,Val,Test}/img/sample_XXXXXX.png, 512x624 = 319,488 uint8 values). Crack masks (anno/) and CVM centerline geojson are labels: exclude them, or keep only as auxiliary.
- Estimated samples: 1,634
- Estimated primary values: 522,043,392
- Estimated download bytes: 238,011,522
- Estimated primary bytes: 522,043,392
- Decode path: Download raw/3DCrack_v1.zip (md5 62188344ebdb4a4fef2618de9471df50, 238,011,522 bytes) with curl -C -. Python zipfile reads the members, keeping only '/img/' members and skipping anno/ and CVM/. A pure-stdlib PNG decoder (zlib inflate + scanline unfilter, filters 0-4) handles color type 0, bit depth 8. Write each image row-major as raw uint8. I validated this decoder on sample_000009.png: IHDR 512x624, ct=0, bd=8.
- Novelty kind: new_modality
- Measurement type: pavement_laser_range_image
- Instrument line: Vehicle-mounted 3D line-laser pavement imaging system (LCMS-class), Georgia Tech Smart City Infrastructure Group statewide Georgia surveys
- Archive collection: huggingface_datasets
- Novelty evidence: novelty.py --url https://huggingface.co/datasets/THiNK327/3DCrack --terms pavement crack 'range image': no recipe, registry, ledger, downstream or downstream_registry match. The only term hit was 'crack' in an unrelated EBSD recipe. There is no pavement or road-surface range/profilometry measurement_type in --vocabulary (372 types). The nearest existing types are laser returns (per-point intensity) and AFM height codes at 16 bits; neither is vehicle-borne pavement depth imaging. This is the transport-infrastructure focus domain.
- Homogeneity: One instrument class and one producer: the Georgia Tech SCI Group's 3D line-laser pavement survey system. Statewide Georgia surveys over 10 years. One fixed geometry (512x624, ~4 mm/px) and one published 8-bit range encoding. Train/Val/Test are splits of the same material and can be pooled as one series. Crack-free images (382) are the same material, so keep them.
- Risks: (1) zlsim: this is noisy, narrow-range grayscale (sample_000009: values 87-160, 69 distinct levels, H0 4.19, delta-H 3.34, vertical-delta H 3.29, zlib 0.48, lzma 0.45). That is the profile behind past WEAK verdicts for noisy 8-bit rasters. My pre-build feature probe, using zlsim.sample_features plus percentile_distance against the 370-family 8-bit library, put the nearest family at 0.069 (ooi_ce02shbp_vel3d_adv_amplitude_correlation_u8), with polyhaven roughness at 0.105. That is above the 0.05 redundancy threshold but measured on one sample only, and the compression-loss half of the gate is untested. (2) The 8-bit range encoding is the dataset's published representation. The raw LCMS-class sensor output may be 16-bit, so the judge should accept the pinned published 8-bit range image as native. (3) A single zip: the download is ~238 MB to keep ~522 MB of decoded primary. A cap on images is fine, but the whole population fits under 1 GB.
- Probe evidence: HEAD/range GET with -L on raw/3DCrack_v1.zip: x-linked-size and content-length 238011522, range requests honoured. I read the central-directory tail and saw 1,386 img entries in the partial tail; the README gives 1,634 total (1,139 train, 245 val, 250 test). I range-fetched one local member (sample_000009.png, 136,753 bytes compressed), inflated it, and decoded it: 512x624 grayscale 8-bit. README fields table: 'image | Range image (8-bit PNG)'.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_215329_860496.jsonl`).
