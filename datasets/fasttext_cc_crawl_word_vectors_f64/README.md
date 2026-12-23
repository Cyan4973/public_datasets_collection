# fastText Common Crawl 157-language word vectors (leading 2,000 words), float64

Source: fastText "Word vectors for 157 languages" (Grave, Bojanowski, Gupta, Joulin,
Mikolov, LREC 2018), <https://fasttext.cc/docs/en/crawl-vectors.html>. The vectors are
CBOW models with char 5-grams, window 5, 10 negatives and 300 dims, trained on Common
Crawl + Wikipedia. Each language has one text file
`https://dl.fbaipublicfiles.com/fasttext/vectors-crawl/cc.<lang>.300.vec.gz`, where words
are sorted by descending frequency.

License: CC BY-SA 3.0. The page quote is "The word vectors are distributed under the
Creative Commons Attribution-Share-Alike License 3.0." `download.sh` re-checks it.

## What is collected

- 158 samples, one per language code linked from the crawl-vectors page (the page says
  "157 languages" but links 158 codes). Every one returned HTTP 200 on 2026-12-22 and
  none returned 404. Sizes, ETags and Last-Modified (all 2019-01-18) are pinned in
  `scripts/languages.tsv`.
- Each sample is the language's embedding matrix bounded to its first 2,000 word rows,
  i.e. the 2,000 most frequent words, as row-major `2000 x 300` little-endian float64
  (4,800,000 bytes).
- Total: 94,800,000 values, 758,400,000 bytes. Download is about 331 MB of range
  prefixes instead of 89 GB of full files.

The full matrix (up to 2M x 300, about 4.8 GB as f64 per language) exceeds the
repository cap. The bounded subset is a frequency-ranked vocabulary cut, taken the same
way in every language. It is not a feed or arbitrary query (protocol rule 7).

## Value regime and width

- The text release prints every component with exactly 4 decimals (`-0.1079`,
  `0.0034`), so values lie on a 1e-4 lattice. The range is about -2.3..+3.2 (zh
  probed -8.24..+5.37), with 6k-15k distinct values per 600k.
- Each token is parsed once to its correctly rounded binary64 value, with no rescaling.
  Only about 0.17% of these decimals are exactly representable in float32, so f64 is
  the exact parse of the published text. Storing an int16 code (x1e4) would be a local
  remap.
- Excluded:
  - `wiki.<lang>.vec`: the 2016 release, printed with 5 significant digits like GloVe,
    so a different regime
  - aligned vectors
  - `.bin` models
  - any other embedding release (e.g. PyTorch-BigGraph)

## Pipeline

- `download.sh`
  1. Fetches the crawl-vectors page and checks the license sentence and that every
     pinned language is still linked.
  2. For each language, sends a ranged GET of the first 2 MiB. Every `206` response
     must carry the pinned S3 ETag and `Content-Range .../<pinned total>`.
  3. Runs `scripts/fasttext_vec.py check-prefix`, which decodes the gzip prefix and
     requires:
     - a header of `<vocab> 300` with vocab >= 2000 (large languages say `2000000`;
       bo 77425, yo 151125, my 335230 declare their own vocab)
     - 2,000 complete rows plus a 50-line read-ahead margin
     - at least 301 space tokens per row, with the last 300 tokens all matching
       `-?\d+\.\d{4}`
     - at least 1,000 distinct values
  4. If the prefix is short, extends it in 1 MiB steps up to 6 MiB. Probes needed
     1.31-1.43 MB of gzip for en, zh, ja, ar, th, my, bo and yo.
  5. For the 8 probed languages, also requires the decoded-slice sha256 pinned at
     authoring. For the others it records that hash in
     `downloads/<id>/prefix_manifest.jsonl`.
  6. Logs any language that fails (404 etc.) and exits non-zero.
- `build.sh`: `scripts/fasttext_vec.py build`. Re-decodes each prefix, checks the
  recorded slice hash, and writes `cc_<lang>.bin` plus `index/<id>/samples.jsonl` with
  shape, language, ETag, vocab header, slice hash, sha256, min/max and distinct count.
- `verify.sh`: `scripts/verify_vec.py`, an independent decoder (`gzip.GzipFile`
  readline, `rsplit`, exact integer code / 1e4). It compares every sample byte for
  byte, then checks:
  - index fields, slice hashes and pins
  - manifest `sample_count` / `total_size_bytes`
  - finiteness and plausible range
  - at least 1,000 distinct values, fewer than 1% duplicate rows, and no duplicate
    samples

## Authoring evidence (2026-12-22)

- Early Strict v2 gate on 8 probe languages (ar, bo, en, ja, my, th, yo, zh): **STRONG**.
  - Nearest family: `tr_ood:dualcomb_ottt_clock_offset_f64` at fdist 0.475.
  - No clones; downstream GloVe is not among the 10 nearest.
  - best_bf 5.33, production gap +0.43%.
- `novelty.py --terms fasttext fbaipublicfiles "word vectors" crawl-vectors`: only this
  candidate matches. The URL mode was skipped because of a malformed URL elsewhere in
  the repo.

## Build evidence (2026-12-22, all 158 languages)

- `build.sh` and `verify.sh` pass: 158 samples, 94,800,000 values, 758,400,000 bytes,
  f32-exact share 0.00169. Distinct values per sample range from 4,745 (dv) to 13,464 (zh).
- `gate.py` passes with no warnings.
- Full Strict v2 gate: **STRONG**, no redundant series, no sibling clones.
  - Nearest family: `tr_ood:dualcomb_ottt_clock_offset_f64` at fdist 0.475
    (d_bf 0.023, c_top3 0.248).
  - best_bf 5.52, production gap +0.46%, mode share 0.0013.
- Strict v2 also gives an advisory interleave warning (lag 3, ratio 0.252). It is an
  artifact of the screen, which reads float64 bit patterns as uint64. On zero-centred
  data the sign bit dominates those differences, so the medians swing erratically: on en
  the lag-2 ratio is 273 and the lag-3 ratio 0.83. Recomputed on the float values, the
  median |x[i]-x[i-L]| / |x[i]-x[i-1]| is 0.97-1.04 for L = 2..8 on en, zh and dv. The
  only lag with any structure is the 300-value row stride (ratio 0.74-0.95 in the head
  rows), which is the matrix's own row axis. Nothing is interleaved.

## Caveats

- The leading rows are punctuation and function words in every language. The vectors
  differ per language, but the selection rule is the same.
- The CDN has no versioning. Identity rests on the pinned S3 multipart ETag and total
  size (whole-object content). Slice sha256 values are pinned at authoring only for
  the 8 probed languages.
