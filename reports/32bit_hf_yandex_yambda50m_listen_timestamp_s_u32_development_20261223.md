# Yambda-50M per-user listen timestamps uint32 development

## Outcome

Accepted `hf_yandex_yambda50m_listen_timestamp_s_u32`.

The source is the Yandex Music Yambda-50M sequential listens table on Hugging Face. Each sample is one user's complete chronological listen history. Values are uint32 seconds since the dataset's shared anonymised origin, binned to 5 s.

This is the first Yambda or Yandex material in the corpus, locally and downstream. The nearest 32-bit event-timestamp families are different processes:
- dewiki revision timestamps: absolute Unix seconds, sparse edits.
- Prophesee event-camera timestamps: dense microsecond sensor events.

## Source and rights

- Source: `huggingface.co/datasets/yandex/yambda`, pinned commit `4dcfdd370180347ac75f6ece07d76cac196e3da4`.
- File: `sequential/50m/listens.parquet`, 426,248,769 bytes.
  - LFS sha256 `c07db8326739b23fd4fb0a25037304e78b2e916320ccf1b01dc904d2b1b376c7`, checked by HEAD on every download.
- License: Apache-2.0.
  - The pinned `LICENSE` (sha256 `ca813f6e…e819d`) reads "Copyright 2025 YANDEX LLC / Licensed under the Apache License, Version 2.0".
  - The card front matter says `license: apache-2.0`, and its License section links `[Apache 2.0](LICENSE)`.
  - The HF API reports gated=False and private=False.
  - The pinned repo tree contains no other terms file.
- The research-purposes sentence:
  - The card's Overview says "The Yambda dataset is published exclusively for scientific and research purposes."
  - It states the purpose of the release. It has no operative restriction: no "may be used … only", no non-commercial term, no terms of access.
  - It comes from the same rights holder that issued the Apache-2.0 LICENSE.
  - It is treated like the accepted HDR+ "main intention … scientific purposes" sentence.
  - It is unlike the blocked Wallhack, SuiteSparse, DurLAR and AlphaMissense cases, where explicit restrictive terms conflicted with the licence.
  - The sentence is quoted in the manifest's license notes.
- Paper: arXiv:2505.22238 (CC BY 4.0).

## Shape and conversion

- `download.sh` range-fetches only three pieces:
  - the parquet trailer;
  - the 2,110-byte footer (sha256 pinned);
  - the `timestamp.list.element` column chunk: bytes 37,183..161,395,251, 161,358,069 bytes, assembled sha256 `53139997…ed84` pinned, fetched in 16 MiB pieces that must return HTTP 206.
- The column is parquet INT32 / UINT_32 (logical unsigned 32), LZ4_RAW codec, 178 v1 data pages with PLAIN values, rep levels at bit width 1 and def levels at bit width 2.
- A pure-stdlib reader decodes it:
  - Thrift compact parsing, an LZ4 block decoder and RLE-hybrid levels;
  - users are split at repetition level 0;
  - values are written unchanged, little-endian.
- uid, item_id, is_organic, played_ratio_pct and track_length_seconds are neither downloaded nor emitted.
- The value policy (build and verify) enforces:
  - 5-s lattice;
  - non-decreasing within each user;
  - values within the footer statistics;
  - value and row counts equal to the footer;
  - at most 1% constant samples.

## Accepted output

| | |
|---|---|
| Series | `listen_timestamp_s_u32` (primary, native_numeric, uint32 LE) |
| Samples | 9,238 user rows (= footer num_rows; 0 null or empty skipped) |
| Values | 46,467,212 (= footer num_values) |
| Bytes | 185,868,848 |
| Sample length | min 6, median 3,023.5, max 27,617 values |
| Value range | 0..26,000,000 s (= footer statistics); 99.7% > 65,535 |
| Zero-delta fraction | 0.190 |
| Constant samples | 0 |
| Aggregate decoded SHA-256 (row order) | `42c12a470692e33390ffdeab487da1ed97ac9cb10fb3a5f047fa95c8be8b9912` |
| Strict v2 | OK. best_bf 4.10 (zl.delta_int), gap 0.16%. Nearest jhu_covid19_confirmed_global_daily at fdist 0.19, d_bf 0.68, c_top3 0.86. |

## Judge checks

- **Gate:** `gate.py` gives PASS with no warnings.
- **verify.sh:** I re-ran it myself. It passed using liblz4 as the independent LZ4 decoder: verify=ok, 9,238 samples, range [0, 26,000,000].
- **Independent decode:** I wrote my own page walker in `/tmp`, sharing no code with the recipe. It covers Thrift page headers, liblz4 decompression and RLE level decoding.
  - It found 178 pages, 46,467,212 values and 9,238 row starts.
  - It matched all 9,238 sample files byte for byte.
  - The aggregate hash above matches.
- **Bytes:**
  - All sample hashes are unique.
  - The delta distribution is 0 s at 19%, 5 and 10 s from skips, a 150–230 s mode at track durations, and 4.6% gaps longer than 1 h.
  - First values spread over 0..20M and last values cluster near 26M, which is consistent with one global clock.
  - This rules out "5-s units" (deltas would then imply 16-minute tracks) and per-user re-basing.
- **Rights:** I read the LICENSE, the card and the API record myself, and listed the repo tree at the pinned commit. I compared the research-purposes wording against registry precedent: HDR+ accepted; Wallhack, SuiteSparse, DurLAR and AlphaMissense blocked.
- **Novelty:**
  - `novelty.py --terms` matches only this staging recipe.
  - `--type/--instrument/--archive` returns 0/0/0.
  - `--url` crashes on a malformed corpus URL (a known tool bug), so I grepped the manifests directly.
  - The vocabulary's nearest event-timestamp families are a different process or a different width.
- **Scripts:** build.sh and verify.sh make no network calls, and no script contains credentials.
- **Noted, not blocking:**
  - 26% of users have fewer than 1,000 listens (5% fewer than 100). They are natural records, and the median is 3x the floor.
  - The 50M subset is the coherent bounded choice: the 500M timestamps would exceed the 1 GB cap.
