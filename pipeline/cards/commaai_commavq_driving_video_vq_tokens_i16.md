# commaVQ (comma.ai, MIT): VQ-VAE-Compressed Dashcam Driving Video, 10-bit Codebook Tokens (1200 frames x 8x16 tokens = 153,600 per one-minute 20 FPS segment), Native Int16 .token.npy, One Segment per Sample from Shard data-0000

- Candidate id: `commaai_commavq_driving_video_vq_tokens_i16`
- Width: int16
- Quantity: Per-frame VQ-VAE codebook indices (0..1023, 10 bits) of comma.ai openpilot forward-camera driving video, 128 tokens per frame in 8x16 spatial raster, frames in time order; native little-endian int16 as published
- Source: https://huggingface.co/datasets/commaai/commavq
- Resources: https://huggingface.co/datasets/commaai/commavq/resolve/main/data-0000.tar.gz, https://huggingface.co/datasets/commaai/commavq/resolve/main/_info.json, https://huggingface.co/datasets/commaai/commavq/resolve/main/README.md, https://github.com/commaai/commavq
- License: MIT
- License evidence: https://huggingface.co/datasets/commaai/commavq
- License quote: HF dataset card YAML: 'license: mit' (cardData.license = 'mit', gated = False). The companion repo github.com/commaai/commavq LICENSE reads 'MIT License, Copyright (c) 2023 comma.ai'. The card describes the data itself: 'Each entry of the dataset is a segment of compressed driving video, i.e. 1min of frames at 20 FPS. Each file is of shape 1200x8x16 and saved as int16.'
- Natural record: One dataset entry ('segment') = one <hash>_<n>.token.npy member of the shard tar: one minute of driving video at 20 FPS, shape (1200,8,16) int16 = 153,600 tokens. The sibling .pose.npy (float32) and .json members are skipped.
- Estimated samples: 1,000
- Estimated primary values: 153,600,000
- Estimated download bytes: 516,063,001
- Estimated primary bytes: 307,200,000
- Decode path: curl data-0000.tar.gz (516,063,001 B, LFS sha256 dde70cd3bd6905047e1e4d3e7e6e4fd281eb5d79912f951523e1d217215e84d8) -> Python gzip + tarfile streaming -> for each member ending in .token.npy, parse the NPY v1 header (descr '<i2', fortran_order False, shape (1200, 8, 16)), check 0 <= v <= 1023, write the 307,200-byte body as is. I verified this pure-stdlib path on the first 3 MB of the shard. Suggested cap: the first 1,000 segments in tar order (about 307 MB), or all 2,500 of the shard (768 MB, still under the 1 GB cap).
- Novelty kind: new_modality
- Measurement type: video_vq_tokens
- Instrument line: comma.ai openpilot device road camera, VQ-VAE (128 tokens x 10 bits per frame, 20 FPS)
- Archive collection: huggingface_commaai
- Novelty evidence: No 'video_vq_tokens' or other discrete-video-codebook measurement type exists at any width in novelty.py --vocabulary (closest: video_vae_latent is continuous bf16, llm token streams are text). novelty.py --terms commavq / 'vq tokens' gives no recipe, registry, ledger or downstream match. No grep hit for commavq in datasets/, staging/, pipeline/ or attempts/. The only archive overlap is huggingface_commaai with hf_comma_steering_control_audi_a3_lateral_dynamics_f64 (vehicle_telemetry, 64-bit, different material). comma2k19 CAN, in the pipeline, is a different comma dataset and material.
- Homogeneity: One tokenizer, one codebook (1024 entries), one camera type (comma openpilot device road camera) and one fixed (1200,8,16) layout per segment. Every sample has the same lattice and generation process. Only the token stream is emitted; pose floats and json are excluded. The single scalar component per series is the codebook index in raster-then-time order.
- Risks: (1) Strict v2: the codes are near-uniform 10-bit symbols (entropy 8.9-9.8 bits, zlib 1.74-1.91x, lag-1 equality 0.3-4%). The main structure is frame-to-frame repetition at stride 128 (41-44% equal), which the 20 scale-invariant features and depth-3 ops may not see. It could then sit near other ~10-bit near-uniform u16 families (e.g. event-camera x addresses). (2) Width honesty: the high byte takes only the values 0-3. That is still a genuine 10-bit code space, like the accepted 10/11-bit ADC families and unlike the >99.9%-zero DMSP case. (3) A judge may object that codebook indices have no magnitude meaning (categorical IDs). Precedent: the accepted tokens_bert_gutenberg at 16 bits and downstream tokens_gpt2, plus the protocol's 'documented symbol stream'. Native int16 is the published dtype. (4) The tar is gzip, so a partial cap still needs the whole 516 MB shard unless the builder streams a prefix.
- Probe evidence: 2026-12-20: a 1-byte range GET with -L on data-0000.tar.gz returned 206. The HF tree API lists 40 shards of about 515 MB (_info.json: 40 x 2,500 = 100,000 segments). Pulling the first 3,000,001 bytes and streaming gzip+tar decoded 3 segments. 3b41..._13.token.npy: shape (1200,8,16) '<i2', 153,600 values, min 0, max 1023, 1,024 distinct, H 9.78, same@128 0.442, same@1 0.003, zlib 1.788. 514520..._7: H 9.67, same@128 0.414, zlib 1.742. aa4887..._10: 1,018 distinct, H 8.89, same@128 0.417, same@1 0.04, zlib 1.905.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_035615_946314.jsonl`).
