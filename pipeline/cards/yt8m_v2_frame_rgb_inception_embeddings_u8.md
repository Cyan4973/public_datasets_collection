# YouTube-8M (2018 v2) Frame-Level Visual Features: Native 8-bit Quantized PCA-Whitened Inception-v3 1024-D Embeddings at 1 frame/s, One Sample per Video, UInt8

- Candidate id: `yt8m_v2_frame_rgb_inception_embeddings_u8`
- Width: uint8
- Quantity: Per-second visual CNN embedding: Inception-v3 (ImageNet) penultimate activations, PCA-reduced to 1024 dims, whitened and linearly quantized by Google to 8 bits (value range [-2,2] mapped to 0..255). Primary series = feature_lists['rgb'] bytes, frames x 1024, in time order.
- Source: https://research.google.com/youtube8m/download.html
- Resources: http://us.data.yt8m.org/2/frame/train/index.html, http://us.data.yt8m.org/2/frame/train/trainpj.tfrecord, http://data.yt8m.org/download.py
- License: CC BY 4.0
- License evidence: https://web.archive.org/web/20231128060126/https://research.google.com/youtube8m/download.html
- License quote: There are two versions of the features: frame-level and video-level features. The dataset is made available by Google LLC. under a Creative Commons Attribution 4.0 International (CC BY 4.0) license.
- Natural record: One YouTube video = one tf.SequenceExample record in a frame-level shard: context {id, labels}, feature_list 'rgb' with one 1024-byte bytes_list per second (up to 300 frames). Probe record 1 of trainpj: 151 frames x 1024 = 154,624 values.
- Estimated samples: 1,000
- Estimated primary values: 240,000,000
- Estimated download bytes: 273,633,275
- Estimated primary bytes: 240,000,000
- Decode path: Pure stdlib: TFRecord framing (u64 LE length + u32 masked CRC + payload + u32 CRC) -> hand-written protobuf wire-format walk of SequenceExample (field 1 context map, field 2 feature_lists map -> FeatureList -> Feature.bytes_list.value). Concatenate the per-frame 1024-byte rgb values per video into one uint8 sample. Validated in /tmp on a 400 KB range prefix of trainpj.tfrecord: every frame is exactly 1024 bytes and the audio list is 128 bytes per frame. The audio list and labels are ignored, or kept auxiliary.
- Novelty kind: new_quantity
- Measurement type: learned_video_frame_embedding
- Instrument line: Google Inception-v3 (ImageNet) frame features + YT8M PCA/8-bit quantizer, 1 Hz
- Archive collection: google_youtube8m
- Novelty evidence: novelty.py --url http://us.data.yt8m.org/2/frame/train/ --terms youtube-8m yt8m vggish: no matches in registry, ledger, downstream or downstream_registry. --type learned_video_frame_embedding --archive google_youtube8m: 0/0. Vocabulary has no learned video/image embedding type. Closest are geo_embedding_raster (AlphaEarth i8: spatially smooth satellite axes), llm_hidden_state (bf16/f16) and video_vae_latent (bf16), all different width or structure.
- Homogeneity: One extractor (Inception-v3 + the fixed YT8M PCA/quantization matrix), one quantization, one frame rate, one split (train v2), all from a single pinned shard, so one compression regime. Per-dimension spread is near-constant after whitening (sd ~48-61 across sampled dims), with saturation spikes at 0 and 255.
- Risks: (1) Near-incompressible: order-0 entropy 7.72 bits and delta entropy 7.97 on the probe record. That is novel, but zlsim distance to other high-entropy u8 families is unmeasured; the 1024-periodic lane structure and the 0/255 clipping spikes should differentiate it. (2) Its sibling candidate (AudioSet VGGish, same quantization scheme) could prove mutually redundant: whichever builds second may come out WEAK. (3) Features derived from YouTube videos: Google itself licenses the features CC BY 4.0, but a judge may ask about upstream video rights. The emitted data are model activations, not frames or audio. (4) The current download page redirects to a blog post; the license quote is from the 2023 Wayback snapshot (shards are unchanged since 2018-05). (5) data.yt8m.org root returns 403; use the us.data.yt8m.org mirror, whose index.html lists 3844 shards.
- Probe evidence: HEAD http://us.data.yt8m.org/2/frame/train/trainpj.tfrecord -> 200, Content-Length 273633275, Last-Modified 2018-05-02. A one-byte range GET returned 206. index.html is live and lists 3844 train shards; validate/index.html is also live. A 400 KB range prefix parsed: record 1 = 176,744 bytes, ctx {labels, id}, rgb 151 frames x {1024}, audio 151 x {128}. rgb byte stats: min 0, max 255, H0 7.72, top values 255 (3703), 0 (3558), 131 (1150).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_162033_798557.jsonl`).
