# google_audioset_vggish_embeddings_u8

Google AudioSet v1 released audio features: VGGish-style 128-dimensional
embeddings at 1 Hz, PCA-ed and quantized by Google to 8 bits (compatible with
the YouTube-8M audio features). One sample is one labelled 10-second YouTube
segment (one `tf.SequenceExample`): its `feature_lists/audio_embedding`
frames, in time order, as a raw uint8 `frames x 128` matrix.

- Source page and license: <https://research.google.com/audioset/download.html>
  ("The dataset is made available by Google Inc. under a Creative Commons
  Attribution 4.0 International (CC BY 4.0) license ...").
- Object: `https://storage.googleapis.com/us_audioset/youtube_corpus/v1/features/features.tar.gz`,
  2,588,881,044 bytes, GCS generation `1488737414213291`, ETag
  `"1e44f31aec58d8c2506aedc53d6e69f5"`, Last-Modified 2017-03-05.

## Scope

The tarball is the only distribution of the features (the bucket is not
listable). Its member order, confirmed by a streaming probe on 2026-11-30, is:

| order | directory | tfrecord members | compressed end offset |
|---|---|---|---|
| 1 | `audioset_v1_embeddings/eval/` | 4,062 | ~25.3 MB |
| 2 | `audioset_v1_embeddings/bal_train/` | 4,070 | ~52.8 MB |
| 3 | `audioset_v1_embeddings/unbal_train/` | (not fetched) | 2.59 GB |

The recipe fetches bytes `0-59999999` only, and keeps the eval and
balanced-train splits whole (about 42k segments, about 54 MB of uint8). The
unbalanced training split is out of scope: it would need most of the 2.59 GB
object and would only add more of the same material.

Realized build (2026-11-30): 8,132 tfrecord members (eval 4,062, bal_train
4,070), 42,531 segments (eval 20,371, bal_train 22,160), 54,106,752 bytes.
Frames per segment: 10 for 41,758 segments; 1-9 for 773 segments (including
6 single-frame segments of 128 values). All 256 byte values occur; 9.31% of
values are 0 and 8.93% are 255. Aggregate SHA-256 over the sample bytes, in
index order:
`e5b0c76f33fb58fd66b8cadebeabf959e8cf6ccd15c9833ce370bb09b182ca88`.

Breadth (`zlsim.py gate`, 2026-11-30): verdict **OK**, not STRONG. The
family's own compressor ratio is only 1.041, so the material is close to
incompressible. Nearest neighbours by distance:
- `downstream:cifar10_rgb_32x32`: distance 0.0584, loss 4.2%
- the EK60 i8 split-beam angle families: distance 0.059-0.061, loss 4.2-4.5%
- `local:medmnist_pathmnist_images_u8`: distance 0.064, loss 0.2%

The redundancy thresholds are distance 0.05 and loss 3%.

## Pipeline

1. `download.sh`: checks the license page text and the object identity
   (size, ETag, generation, Last-Modified). It then range-fetches the prefix
   with a manual resume loop: each request asks for `bytes=<have>-59999999`,
   is conditioned on the generation and ETag, and must return HTTP 206 with
   the exact `Content-Range` (`curl -C -` is not combined with `-r`, because
   curl then ignores the range). Finally it checks the gzip magic and
   stream-decodes the prefix up to the `unbal_train/` header, and records the
   prefix SHA-256.
2. `build.sh` → `scripts/audioset_features.py build`: streaming
   `zlib.decompressobj(31)`, then a ustar header walk with checksum
   validation, then TFRecord framing with masked CRC32C on lengths and
   bodies, then a protobuf wire walk of `SequenceExample`. Every frame must be
   exactly one 128-byte `bytes_list` value. Short segments (2-9 frames) are
   kept as their own records and never joined. Output:
   - `samples/<id>/audioset_vggish_audio_embedding_u8/<split>/<member:05d>_<record:03d>.bin`
   - `index/<id>/samples.jsonl` (also `sample_shape`, `split`, `sha256`)
   - `filtered/<id>/segments.jsonl`: auxiliary per-segment metadata (video_id,
     start/end seconds, label ids, tar member, record index). It is not a sample.
   - `filtered/<id>/build_summary.json`
3. `verify.sh` → `scripts/verify_audioset.py`: an independent decode path
   (stdlib `tarfile` stream reader, its own CRC32C/TFRecord/protobuf walk)
   re-derives every sample. It compares bytes and SHA-256, checks the
   index/disk/manifest consistency and split order, and rejects constant
   samples, an overall 0/255 share above 25%, fewer than 256 distinct values,
   and a median below 1,000 values.

`python3 scripts/audioset_features.py selftest --workdir /tmp/...` runs a
synthetic round trip, including truncation and CRC-corruption rejection.

## Notes

- Values 0 and 255 (each about 9%) are genuine quantizer clipping levels.
- Median sample is 1,280 values (10 frames). About 2% of segments are
  shorter.
- Nearest local material: none of the same quantity. The YouTube-8M frame
  candidate (same quantizer family) was screened out. zlsim may sit near
  noise-like uint8 families; record the verdict honestly.
