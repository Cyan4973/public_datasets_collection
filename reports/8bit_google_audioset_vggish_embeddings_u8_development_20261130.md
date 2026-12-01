# AudioSet v1 VGGish 8-bit audio embedding development

## Outcome

Accepted `google_audioset_vggish_embeddings_u8`: Google's released AudioSet v1
audio features. They are 128-dimensional VGGish-style acoustic embeddings at
1 Hz, PCA-ed and quantized by Google to 8 bits (YouTube-8M compatible). One
sample is one labelled 10-second YouTube segment (one `tf.SequenceExample`),
stored as a raw uint8 `frames x 128` matrix.

This is the first learned audio embedding in the corpus, locally or
downstream, at any width. Existing audio families (`pcm_audio`) are
waveforms. The other learned or engineered descriptor families are AlphaEarth
satellite embeddings (i8) and MegaScenes SIFT descriptors (u8), which are
different modalities. Novelty kind: `new_quantity`.

Measured breadth (zlsim) is **OK**, not STRONG. The nearest family is
`downstream:cifar10_rgb_32x32` at distance 0.0584 (compression loss 4.2%),
against a redundancy threshold of distance 0.05 and loss 3%. The material is
close to incompressible: the family's own compressor ratio is 1.041, and zlib
-9 gives 1.089. That makes compression equivalence with other high-entropy u8
families (PathMNIST, ONT/PacBio, loss 0.0-0.2%) nearly automatic, so the
statistical distance is the deciding test.

## Source and rights

- Page: <https://research.google.com/audioset/download.html>
- Object: `https://storage.googleapis.com/us_audioset/youtube_corpus/v1/features/features.tar.gz`
  - 2,588,881,044 bytes
  - GCS generation `1488737414213291`
  - ETag `"1e44f31aec58d8c2506aedc53d6e69f5"`
  - Last-Modified 2017-03-05
- Fetched: bytes 0-59,999,999 only. Every range request is conditioned on the
  generation and the ETag.
- Prefix SHA-256: `6872c5ce637c447deb3c562c4991f691afeb2a3af6a2f01788c7a1cb0fe70bb2`
- License: CC BY 4.0. The page says "The dataset is made available by Google
  Inc. under a Creative Commons Attribution 4.0 International (CC BY 4.0)
  license". It lists the 128-dimensional audio features as one of the
  dataset's two download formats. The CC BY-SA 4.0 ontology is not used.

## Shape and conversion

The tar order is `audioset_v1_embeddings/eval/` (4,062 tfrecord shards), then
`bal_train/` (4,070), then `unbal_train/` (4,096, not fetched). The page lists
12,228 shards in total, which matches.

The build:
1. Stream-inflates the prefix.
2. Walks the ustar headers and validates their checksums.
3. Decodes TFRecord framing and checks the masked CRC32C of every length and
   body.
4. Walks the `SequenceExample` protobuf.
5. Stops at the `unbal_train/` header. A prefix that ends before that header
   is fatal.

Each frame must be exactly one 128-byte `bytes_list` value. Frames are
concatenated in time order and copied unchanged: no dequantization, remap or
reordering, so the series is `native_numeric`. Video IDs, segment times and
label IDs go only to the auxiliary `filtered/.../segments.jsonl`. Short
segments are kept as their own natural records and never joined.

## Accepted output

| | |
|---|---|
| Tar members decoded | 8,132 (eval 4,062, bal_train 4,070) |
| Primary samples | 42,531 (eval 20,371, bal_train 22,160) |
| Distinct video IDs | 42,531 (no eval/bal_train overlap) |
| Frames | 422,709 |
| Primary values and bytes | 54,106,752 |
| Median sample | 1,280 values (10 frames) |
| Minimum sample | 128 values (6 single-frame segments) |
| Maximum sample | 1,280 values |

- Frame histogram: 10 frames for 41,758 segments; 9: 177, 8: 135, 7: 146,
  6: 111, 5: 71, 4: 58, 3: 37, 2: 32, 1: 6.
- Value distribution: all 256 values occur, H0 = 7.324. 0 is 9.31% and 255 is
  8.93% of values; these are the postprocessor's clip levels for [-2, 2].
- Aggregate SHA-256 over the sample bytes:
  `e5b0c76f33fb58fd66b8cadebeabf959e8cf6ccd15c9833ce370bb09b182ca88`

## Judge checks

- **Gate.** `gate.py` PASS with no warnings.
- **verify.sh.** I ran it: OK in 15 s. It re-derived all 42,531 samples
  through an independent stdlib `tarfile` + TFRecord/protobuf decoder, with a
  byte and SHA-256 match for every sample.
- **Independent decode.** My own decoder searches raw bytes for the
  frame-encoding pattern `0a 83 01 0a 80 01` inside `feature_lists`. It
  reproduced 351 samples (3,491 frames) from 64 tar members byte for byte,
  including the first and last member of each split.
- **Real embedding structure.** I scanned all 422,709 frames:
  - Per-dimension sd is 57-67 for dims 0-7, about one unit of whitened
    variance, and rises to 83-90 with 12-16% clipping at each end for dims
    120-127.
  - Lag-1-second correlation is 0.87 on dim 0, falls to 0.35-0.40 on dims
    120-127, and averages 0.53.
  - No protobuf framing leaks into the samples.
- **Silence.** The digital-silence embedding is 4,420 frames (1.05%). 9
  segments are all silence and 1,678 contain at least one silent frame.
- **Duplicates.** 40 exact-duplicate groups cover 121 samples, i.e. 81
  redundant copies (0.19%). The groups are upstream re-uploads (distinct
  YouTube IDs, identical start time and labels) plus the silent segments.
  This is faithful source content and negligible.
- **Rights.** I read the CC BY 4.0 sentence in the fetched page, and the same
  page covers the feature release. No credentials in the scripts; no network
  access in build or verify.
- **Novelty.**
  - `novelty.py` on the URL and the terms audioset/vggish/yt8m: matches only
    this recipe, plus same-host-only matches with unrelated recipes and the
    never-built, screened-out YT8M visual candidate.
  - The type, instrument and archive lookups return 0/0/0.
  - The downstream 8-bit list has no audio embedding.
- **Volume.** 54.1 MB kept from a 60.0 MB download. Two whole documented
  splits form a coherent cap: the full object would be about 2.4 GB of
  embeddings, over the 1 GB cap. The sample count is in line with precedent
  (cifar10_pixels_u8 has 180k samples, medmnist_pathmnist_images_u8 has
  107k).
