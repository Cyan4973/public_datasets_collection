# Google AudioSet v1 Released Audio Features: Native 8-bit Quantized PCA VGGish 128-D Embeddings at 1 Hz per 10-s YouTube Segment (eval + balanced_train), UInt8

- Candidate id: `google_audioset_vggish_embeddings_u8`
- Width: uint8
- Quantity: Per-second learned audio embedding: VGG-like acoustic model (Hershey et al.) activations, PCA-ed to 128 dims and quantized by Google to 8 bits (compatible with the YT8M audio features). Primary series = feature_lists['audio_embedding'] bytes, frames x 128, in time order.
- Source: https://research.google.com/audioset/download.html
- Resources: https://storage.googleapis.com/us_audioset/youtube_corpus/v1/features/features.tar.gz
- License: CC BY 4.0
- License evidence: https://research.google.com/audioset/download.html
- License quote: The dataset is made available by Google Inc. under a Creative Commons Attribution 4.0 International (CC BY 4.0) license, while the ontology is available under a Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0) license.
- Natural record: One labelled 10-s YouTube segment = one tf.SequenceExample: context {video_id, start_time_seconds, end_time_seconds, labels}, feature_list 'audio_embedding' with one 128-byte bytes_list per second. 98.2% of 2,417 probed eval segments have 10 frames (1,280 values); a few short segments have 2-9 frames.
- Estimated samples: 42,500
- Estimated primary values: 54,000,000
- Estimated download bytes: 75,000,000
- Estimated primary bytes: 54,000,000
- Decode path: Pure stdlib: bounded prefix of features.tar.gz (curl -r 0-N, resumable) -> zlib.decompressobj(31) streaming -> tarfile-style 512-byte header walk -> per-member TFRecord framing -> protobuf wire walk of SequenceExample -> concatenate the 128-byte audio_embedding frames per segment into one uint8 sample. Validated in /tmp on a 3 MB prefix: 2,417 records decoded with consistent 128-byte frames. Drop or flag segments under 8 frames (<1000 values) per the median-floor rule.
- Novelty kind: new_quantity
- Measurement type: learned_audio_embedding
- Instrument line: Google VGGish-style acoustic CNN + PCA/8-bit quantizer, 1 Hz
- Archive collection: google_audioset
- Novelty evidence: novelty.py --url https://storage.googleapis.com/us_audioset/youtube_corpus/v1/features/features.tar.gz --terms audioset embedding: no registry, ledger or downstream source match. The term 'embedding' only hits unrelated SmolLM2/AlphaEarth/MACE downstream rows. --type learned_audio_embedding --archive google_audioset: 0/0. pcm_audio families are waveforms, not learned features.
- Homogeneity: One extractor (VGGish-style model + fixed PCA/quantizer), 1 Hz, 10-s segments, one release (v1, 2017-03). Scope = the eval split (first in the tar) plus the balanced_train split, each taken whole. Per-dim spread rises across PCA dims (sd ~41 to ~86), unlike the whitened YT8M rgb. About 9% of bytes are 0 and 9% are 255 (quantizer clipping).
- Risks: (1) Only one 2.59 GB tarball is offered (object listing denied); the recipe must take a byte-bounded gzip prefix. The probe confirmed eval/ comes first, but the member order after eval (balanced vs unbalanced) is unverified: the builder should stop at a byte cap and keep whatever whole splits or segments it reaches, all from the same extractor. (2) Same quantization family as the YT8M candidate: possible mutual zlsim redundancy if both build. (3) Small natural records (1,280 values) mean ~42k sample files. That is legitimate (natural boundary), but heavy on file count. (4) High entropy (H0 7.33); zlsim distance to existing high-entropy u8 families is unmeasured. (5) YouTube-derived features: rights are covered by Google's CC BY 4.0 grant for the features.
- Probe evidence: HEAD features.tar.gz -> HTTP/2 200, content-length 2588881044, last-modified 2017-03-05. A 3 MB range GET (206) decompressed to 3.97 MB of tar: members audioset_v1_embeddings/eval/*.tfrecord (1.5-23 KB each). Parsed 2,417 records: ctx {labels, video_id, start_time_seconds, end_time_seconds}, frame histogram {10: 2374, 9: 6, 8: 11, 7: 8, 6: 10, 5: 4, 4: 3, 2: 1}. 3,076,096 values, H0 7.33, top values 0 (285,651), 255 (272,524), 126.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_162033_798557.jsonl`).
