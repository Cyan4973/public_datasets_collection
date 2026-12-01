# Microsoft Fluent Emoji 3D Renders, 256x256 RGBA UInt8

`github_fluentui_emoji_3d_render_rgba_u8` collects the decoded pixels of
Microsoft's Fluent Emoji **3D** style: studio-rendered emoji models published
as 256x256 8-bit RGBA PNGs with straight alpha in
[microsoft/fluentui-emoji](https://github.com/microsoft/fluentui-emoji).
Each sample is one emoji: 262,144 uint8 values, interleaved R,G,B,A,
row-major.

## Source and pinning

- Repository: `microsoft/fluentui-emoji`, commit
  `1ffb34c752ecf5d402f04cfb4b392c77f57c54bc` (2026-08-24).
- Files come from `https://raw.githubusercontent.com/microsoft/fluentui-emoji/<commit>/<url-encoded path>`.
  The recipe does not use the GitHub API, which is rate-limited, or jsDelivr,
  which refuses this package because it exceeds jsDelivr's size limit.
- `sources.tsv` is the frozen inventory: git blob SHA-1, repo path, emoji
  folder and tone folder, one row per file. It was produced from a blobless
  clone (`git clone --filter=blob:none --no-checkout`) with
  `git -c core.quotepath=false ls-tree -r <commit>`. Its SHA-256
  (`5aefaa4b...09dc`) is pinned in `download.sh` and in the manifest.
- `excluded.tsv` lists the 19 candidates that are rejected for format (see
  below), with the reason for each. Its SHA-256 (`4cce635e...930a`) is
  pinned in `download.sh`, which also checks that it shares no blob with
  `sources.tsv`.
- Every downloaded file is checked against its git blob SHA-1, so each file
  has its own content checksum without a separate size table.

## Selection policy (one sample per emoji, default rendering)

At the pinned commit the repository has 3,145 3D PNGs:

| group | files | kept |
|---|---:|---:|
| `assets/<name>/3D/<name>_3d.png` (no skin-tone variants) | 1,285 | 1,265 |
| `assets/<name>/Default/3D/<name>_3d_default.png` | 310 | 310 |
| `assets/<name>/{Light,Medium-Light,Medium,Medium-Dark,Dark}/3D/...` | 1,550 | 0 |

- The five non-default skin tones are recolourings of the same render. They
  would add 1,550 near-duplicate silhouettes, so they are excluded.
- `Grinning cat` has a git blob identical to `Cat face` (same bytes). Only
  `Cat face` is kept.
- `Piñata` has a non-ASCII path that git quotes by default. It is included,
  percent-encoded as UTF-8 in the URL. Its sample file name is ASCII-folded
  to `pinata`.
- 19 renders are not stored as 256x256 8-bit RGBA, so they are excluded
  rather than converted (`excluded.tsv`). The first download run fetched them
  and confirmed each matches its git blob before rejecting it on format:
  - 17 `Japanese ... button` renders (acceptable, application, bargain, ...,
    vacancy) are palette PNGs (IHDR colour type 3). Expanding them through
    PLTE/tRNS would mix a quantized palette regime into the native RGBA
    renders.
  - `Keycap 5` and `Ringed planet` are 256x264 (IHDR height 264).
  All 19 are no-variant emojis. None of the Default-tone files is affected.
- The Color, Flat and High Contrast styles are SVG-only, so they are out of
  scope.

Result: **1,575 samples, 412,876,800 bytes** (1,575 x 262,144).

## Conversion

`scripts/fluent_png.py` is pure standard-library Python:

1. Chunk walk with a CRC check on every chunk. IHDR must be the first chunk
   and equal `(256, 256, 8, 6, 0, 0, 0)`. IDAT chunks must be consecutive.
   IEND must be last with no trailing bytes. Any other colour type, bit depth,
   size or interlace is rejected, never converted.
2. zlib-inflate the concatenated IDAT data. It must be exactly
   256 x (1 + 1024) bytes, with the stream fully consumed.
3. Undo PNG filter method 0 (types None/Sub/Up/Average/Paeth, bpp = 4).
   `build` uses a word-parallel (SWAR) implementation for Sub/Up/Average.
   `verify` uses a literal per-byte transcription of the PNG specification, so
   the two decode paths are independent.
4. Write R,G,B,A interleaved, top row first, as raw uint8.

Straight alpha is kept as stored. RGB under alpha = 0 is not modified. The
probed files store (0,0,0,0) there.

The self-test (run by all three scripts) encodes synthetic 256x256 RGBA images
using all five filter types, multiple split IDAT chunks and an ancillary
chunk. Both decoders must reproduce them byte-exact, and the self-test also
checks that malformed variants (colour type 2, interlaced, CRC corruption,
truncation) are rejected.

## Fill and transparency

The background is fully transparent, so value 0 is the dominant byte. In
four probed files the share of fully transparent pixels was 0.38 (grinning
face), 0.47 (boy), 0.63 (piñata) and 0.77 (check mark). `build` writes
`filtered/<id>/ingest_stats.json` with the distribution of per-sample mode
fractions and alpha-0 fractions and the number of samples at or above 0.8.
Thin emojis may exceed 0.8.

Realized over all 1,575 samples:
- Fully transparent pixel fraction: min 0.012, median 0.528, mean 0.522, p95 0.782, max 0.903.
- Per-sample byte mode: value 0 in 1,477 samples and 255 in 98 (large opaque emojis whose alpha plane dominates). Mode fraction: median 0.528, p95 0.782, max 0.903.
- 59 samples (3.7%) have a mode fraction of 0.8 or more. None exceeds 0.91.
- No sample has non-zero RGB under alpha 0.

`verify` rejects only samples that are more than
97% transparent, constant, have an all-0 or all-255 alpha plane, or have
fewer than 16 distinct colour values.

## Scripts

- `download.sh`: checks the `sources.tsv` hash and runs the self-test. It
  fetches the LICENSE (SHA-256 and MIT phrases checked) and then the PNGs in
  up to 5 resumable rounds (`curl --parallel --parallel-max 8 --retry 5`).
  Each round fetches only files that are missing or fail their hash. Each
  `.part` file is promoted only after its git blob SHA-1 and PNG structure
  validate. The script finishes with a full check of all 1,575 files.
  Download: 53,809,956 bytes of PNGs plus the LICENSE.
- `build.sh`: decodes from local files only. It writes
  `samples/<id>/fluent_emoji_3d_rgba_u8/NNNN_<stem>.bin`,
  `index/<id>/samples.jsonl` (standard fields plus shape, source path, URL,
  blob id, sample SHA-256 and per-sample statistics) and the ingest stats. It
  fails on any duplicate decoded raster.
- `verify.sh`: re-decodes every PNG with the reference decoder and compares
  the result byte-exact. It also checks index fields, file set, uniqueness,
  manifest `sample_count`/`total_size_bytes`, and degeneracy.

## License

MIT License, Copyright (c) Microsoft Corporation (`LICENSE` at the pinned
commit). The repository README has no separate carve-out for the image
assets. Keep the copyright and permission notice when redistributing.
