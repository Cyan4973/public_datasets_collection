# FPP-ML-Bench (VIRTUS-FPP, NVIDIA Isaac Sim, MIT): Photorealistic Simulated Structured-Light Fringe-Projection Profilometry Camera Images (960x960 8-bit grayscale PNG), Single-Shot Input Frame A_0 per Object-Viewpoint, UInt8

- Candidate id: `hf_fppmlbench_virtus_fringe_projection_images_u8`
- Width: uint8
- Quantity: Camera-recorded grayscale intensity (8-bit DN) of sinusoidal fringe patterns projected onto 50 YCB-style household and industrial objects, as rendered by the VIRTUS-FPP virtual structured-light 3D scanner (projector plus camera, 1.5-2.1 m range). This is the raw measurement image that phase-shifting profilometry demodulates into depth.
- Source: https://huggingface.co/datasets/aharoon/fpp-ml-bench
- Resources: https://huggingface.co/datasets/aharoon/fpp-ml-bench/resolve/4b4a095c2e8018a19dced96d5f8991c1b10ce874/fpp_synthetic_dataset/{object}/{A0|A60|A120|A180|A240|A300}/A_0.png, https://huggingface.co/api/datasets/aharoon/fpp-ml-bench/tree/main/fpp_synthetic_dataset, https://github.com/AnushLak/fpp-ml-bench, https://arxiv.org/abs/2601.08900
- License: MIT
- License evidence: https://huggingface.co/datasets/aharoon/fpp-ml-bench/raw/main/README.md
- License quote: README front matter: 'license: mit'. The HF API cardData.license is 'mit' and the repo tag is 'license:mit'.
- Natural record: One rendered camera exposure: a 960x960 single-channel 8-bit PNG fringe image of one object at one viewpoint. A_0 is the documented single-shot model input. There are 50 objects x 6 viewpoints = 300 records.
- Estimated samples: 300
- Estimated primary values: 276,480,000
- Estimated download bytes: 35,000,000
- Estimated primary bytes: 276,480,000
- Decode path: Use curl to fetch each A_0.png (75-180 KB) at the pinned revision. Decode with pure stdlib: zlib inflate of the IDAT stream, then PNG scanline unfiltering (filters 0-4), colour type 0, bit depth 8. Validated on 13 frames: each gives 960x960 = 921,600 uint8 values. Emit raw uint8 per image. The object list (50 directories) comes from the HF tree API. Verify by re-decoding and checking dims, bit depth and colour type.
- Novelty kind: new_modality
- Measurement type: structured_light_fringe_image
- Instrument line: VIRTUS-FPP virtual fringe-projection profilometer (NVIDIA Isaac Sim camera+projector, 960x960 8-bit grayscale)
- Archive collection: huggingface
- Novelty evidence: novelty.py --url/--terms found no local, staging, registry or pipeline match. The only hits were unrelated 'projection' families (CT, neutron, TEM). --type structured_light_fringe_image has 0 members. Mini gate on 8 A_0 frames: own_ratio 10.59. mitbih_v2_u8 sat at distance 0.054 with loss 0.051, and mitbih_v1_u8 at distance 0.0725 with loss 0.0. No family met both redundancy conditions, so the expected verdict is OK. Adding the A_7, A_25 and A_40 frames put the nearest family at about 0.098.
- Homogeneity: Single generator (VIRTUS-FPP in Isaac Sim), single virtual camera (960x960, grayscale, 8-bit), same projector setup and range, and the same frame index (A_0) for all 300 viewpoints. If more sequence frames are added, use a fixed frame set per viewpoint for every viewpoint. Do not use the training_datasets/ duplicates or the bg-removed variants.
- Risks: 1) Simulated rendered measurement images; the precedents are the synthetic PIV particle images and the Procgen frames, both accepted. 2) Modest breadth margin for A_0 only: the nearest distance is 0.054. 3) There is a mirror at mengmengqqq/fpp-ml-bench; pin aharoon at sha 4b4a095c2e8018a19dced96d5f8991c1b10ce874. 4) The GitHub repo shows no license, but the dataset card is MIT. 5) Mode share is low (2-12%).
- Probe evidence: HF API: license:mit, gated False, sha 4b4a095c..., lastModified 2026-02-03; 18,600 PNG; 51 entries under fpp_synthetic_dataset (50 objects + depth_information). hammer/A120 holds 52 A_*.png files totalling 14.5 MB. HEAD on a PNG returned 302 then 200 via the CDN, x-linked-size 101872. 13+ frames decoded: 960x960, bit depth 8, colour type 0, 177-214 distinct values, top value share 2-12%.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_222326_610613.jsonl`).
