# commaVQ driving-video VQ-VAE token int16 development

## Outcome

`commaai_commavq_driving_video_vq_tokens_i16` is accepted. It is the corpus's first discrete visual-codebook symbol stream. comma.ai's commaVQ release compresses forward-road-camera dashcam video frame by frame with a VQ-VAE, into an 8x16 grid of 10-bit codebook indices. It publishes each one-minute, 20 FPS segment as one `(1200, 8, 16)` int16 NPY tensor.

How it differs from neighbouring families:
- **Local text token families** (`tokens_bert_gutenberg`, `tokens_t5_gutenberg`) and **downstream** `tokens_bert/gpt2/t5`: those are Zipfian text-vocabulary IDs produced by local tokenization. Here the published artifact is itself the int16 tensor. Its 1,024 symbols are close to uniform, and its redundancy is temporal: the same grid cell often keeps its code from one frame to the next (lag 128).
- **comma2k19 and commaSteeringControl recipes**: same company and same HF host, but CAN, pose and lateral-control signals, a different material.

## Source and rights

- **Source:** official `commaai/commavq` Hugging Face dataset repository, pinned to revision `40c2c5365e32a225bd9fbd8a52cb404d788da24a`.
- **Shard:** `data-0000.tar.gz`, 516,063,001 bytes, LFS SHA-256 `dde70cd3bd6905047e1e4d3e7e6e4fd281eb5d79912f951523e1d217215e84d8`.
- **Population:** 40 shards × 2,500 segments = 100,000 segments, per `_info.json` (sha256 `4ee222bb…8439`).
- **License: MIT.**
  - The dataset card at the pinned revision (sha256 `6b071f28…3d6e`) declares `license: mit` in its YAML front matter. That card sits on the repository that hosts the shards, so the grant covers the data objects.
  - The companion repository's LICENSE reads "MIT License, Copyright (c) 2023 comma.ai".
- **Privacy:** no personal data. The encoder is deliberately very lossy (128 tokens per frame), segment names are opaque hashes, and the `.pose.npy` and `.json` members are not emitted.

## Shape and conversion

- **Natural record:** one segment, i.e. one `<hash>_<n>.token.npy` member, giving one sample of 153,600 values (1,200 frames × 8 rows × 16 columns). Order is frame-major, then row-major within the token grid.
- **Build:**
  - streams the shard with `tarfile` (no extraction);
  - requires NPY descr `<i2`, `fortran_order` False, shape (1200,8,16), a 307,200-byte body and every value in 0..1023 (any violation is fatal);
  - writes the body byte-for-byte: no remap, no reorder, no width change.
- **Width:** int16 is the upstream dtype. The codes use 10 bits (high byte 0-3), an honest code space as with 10/12-bit ADC families, not a widened one.
- **Exclusion rules:** fewer than 100 distinct tokens, or an exact duplicate payload. They are recorded in `ingest_stats.json`; nothing was excluded.
- **Subset:** the first 1,000 kept segments in tar order. The last one is member ordinal 2997 of 7,500. All 2,500 token members in the shard are still header-validated.

## Accepted output

- Primary series: `commavq_vq_tokens_i16`, int16, little-endian
- Samples: 1,000, from 986 distinct drives
- Primary values: 153,600,000
- Primary bytes: 307,200,000
- Sample size: 153,600 values (307,200 bytes) each
- Value range: 0..1023 in every sample
- Distinct tokens per segment: 974-1,024 (median 1,024)
- Fraction equal to the same cell one frame earlier: 0.123-0.698 (median 0.394)
- Fraction equal to the previous token: 0.0013-0.0397 (median 0.0044)
- zlib-9 ratio: 1.45-3.08x (median 1.71x)
- Aggregate SHA-256: `9c30eebebc25e75cc8f423dd6599b71747b10547427d4501ac4722fbb4c1d8c3`
- Strict v2: STRONG. Nearest family `tr_train:cov_aspect` at fdist 0.416 (d_bf 0.199, c_top3 0.380); best_bf 2.02 with top op `zl.field_lz`; transformer gap -15.84%. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself (exit 0): verify_ok, 1,000 samples, 0 excluded, 2,500 token members, aggregate SHA-256 as above. Its tar walker and regex NPY parser are separate from build's `tarfile` + `literal_eval` path.
- **Tar spot check:** my own gzip read of tar member 0 (`3b41c0fa…_13.token.npy`, header `{'descr': '<i2', 'fortran_order': False, 'shape': (1200, 8, 16)}`) matched sample 0's body byte-for-byte.
- **Bytes:** I read samples at ranks 0, 1, 50, 137, 250, 401, 500, 666, 800 and 999 with `struct`.
  - All span 0..1023 with high byte 0-3, evenly spread.
  - Entropy is 9.39-9.80 bits per sample; pooled H is 9.86 bits and the top code has a 0.26% share.
  - Lag-1 equality is 0.2-0.6%; lag-128 equality is 0.19-0.63, decaying over lags 256 and 1280.
  - No frame is identical to the previous one; each cell uses 132-516 distinct codes per segment.
  - Same-route and random segment pairs share 0.1-0.55% of positions, i.e. chance level: no near-duplicates.
- **Network and credentials:** only `download.sh` uses the network (curl), and no script contains credentials.
- **Rights:**
  - I read the pinned card locally and checked its sha256.
  - The HF API reports revision 40c2c536 as HEAD, `gated` False, `license:mit`.
  - I fetched the GitHub LICENSE myself.
- **Novelty:** `novelty.py` (`--url`, `--terms`, `--type`, `--instrument`, `--archive`, `--vocabulary`) finds no commavq or video-VQ-token match locally, in the registry, the ledger or downstream. I ran it from a `/tmp` copy patched only to skip a malformed URL elsewhere in the corpus that crashes Python 3.14 `urlparse`; the repository's `novelty.py` itself crashes on this input. Labelled `new_source`, not `new_modality`, because text token-ID streams and video (decoded frames, VAE latents) already exist.
- **Minor nits for later cleanup (no effect on the data):**
  - The manifest origin note says "the last shard has 250 per _info.json", but `_info.json` lists all 40 shards at 2,500 (100,000 total).
  - Index `axes` (`token_row`, `token_col`) differ cosmetically from manifest `sample_axes` (`token_row_8`, `token_col_16`).
