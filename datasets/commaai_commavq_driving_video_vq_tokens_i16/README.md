# commaVQ driving-video VQ-VAE tokens (int16)

commaVQ is comma.ai's MIT-licensed set of 100,000 one-minute driving
segments. The video comes from the openpilot device's forward road camera.
Each frame was compressed by a VQ-VAE into an 8x16 grid of codebook indices
("128 tokens of 10 bits each"). Each segment is published as one NPY tensor of
shape `(1200, 8, 16)` with dtype `<i2` (1,200 frames at 20 FPS). The dataset is
meant for training GPT-style world models on these token streams.

This recipe collects the token tensors of the first 1,000 segments, in tar
order, of shard `data-0000.tar.gz` (which holds 2,500). One segment is one
sample, written byte-for-byte as published:

- values: categorical codebook indices `0..1023` stored as little-endian int16
  (the high byte is 0-3)
- layout: frame-major, then row-major inside the 8x16 token grid (C order of
  `(frame, row, col)`)
- 153,600 values = 307,200 bytes per sample; 1,000 samples = 307,200,000 bytes

These values are symbols, not magnitudes. The protocol accepts them as a
documented symbol stream: the published, machine-facing input of the commaVQ
GPT model. The precedent is the accepted `tokens_bert_gutenberg` family at 16
bits. Unlike that family, nothing is tokenized locally: the int16 tensor is the
upstream artifact itself. The redundancy is temporal. A cell's code often
repeats from one frame to the next (lag 128): 27-61% of tokens in the probed
segments. Neighbouring tokens within a frame are almost independent
(0.2-4% equal), and zlib gets only 1.5-2.3x.

Skipped: the per-segment `.pose.npy` (float32 ego-motion, a different
quantity and width) and `.json` (member sizes).

## Run

```bash
bash staging/commaai_commavq_driving_video_vq_tokens_i16/download.sh
bash staging/commaai_commavq_driving_video_vq_tokens_i16/build.sh
bash staging/commaai_commavq_driving_video_vq_tokens_i16/verify.sh
```

`download.sh` fetches the dataset card and `_info.json` at revision
`40c2c5365e32a225bd9fbd8a52cb404d788da24a` and checks their SHA-256, the
`license: mit` line, and that shard 0 holds 2,500 segments. It then downloads
the shard, resumably, and pins it by size (516,063,001 B) and LFS SHA-256
(`dde70cd3...84d8`). Finally it parses the first five token members.

`build.sh` streams the shard with `tarfile` (no extraction) and validates every
`.token.npy` member. Wrong descr, shape, order, body length, or a value
outside 0..1023 is fatal. It keeps segments in tar order. A segment is excluded
only if it has fewer than 100 distinct tokens or exactly duplicates an earlier
one, and exclusions are listed in
`.data/filtered/<id>/ingest_stats.json`. Build stops collecting at 1,000
samples but still validates the headers of all 2,500 token members. It writes
`.data/index/<id>/samples.jsonl` with per-sample source member, tar ordinal,
min/max from the stored int16, distinct-token count and SHA-256.

`verify.sh` re-derives the selection with an independent hand-written ustar
walker and a regex NPY parser. It compares every byte and index field and
checks the aggregate SHA-256, duplicates, frozen segments, the global range,
and the manifest's `sample_count` and `total_size_bytes`.

Logs go to `.data/logs/commaai_commavq_driving_video_vq_tokens_i16/`.

## Notes and risks

- Scope: 1,000 of the 100,000 published segments (one shard of 40). This is
  a deterministic bounded subset of about 307 MB, more than the roughly 100 MB
  per family that downstream selection takes. The whole shard must be
  downloaded (516 MB) because gzip cannot be range-read.
- Strict v2: these are near-uniform 10-bit symbols. If the gate reports
  them as redundant, the tokens are not to be reordered or re-encoded to
  rescue the family.
- License: the HF card YAML says `license: mit`. The commavq GitHub repository
  LICENSE is MIT too ("Copyright (c) 2023 comma.ai", checked 2026-12-20).

## Realized build (2026-12-20)

- 1,000 samples, 153,600,000 values, 307,200,000 bytes; nothing excluded.
  The 1,000th kept segment is tar member 2997, out of 7,500.
- All 2,500 token members in the shard validated; global range 0..1023.
- Per segment: 974 to 1,024 distinct tokens (median 1,024). Median 39.4% of
  tokens equal the token one frame earlier, and 0.44% equal the previous
  token. Median zlib-9 ratio 1.71x.
- Aggregate SHA-256 `9c30eebebc25e75cc8f423dd6599b71747b10547427d4501ac4722fbb4c1d8c3`.
