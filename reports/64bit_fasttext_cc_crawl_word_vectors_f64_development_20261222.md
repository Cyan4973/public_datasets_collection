# fastText Common Crawl word vectors float64 development

## Outcome

Accepted `fasttext_cc_crawl_word_vectors_f64`, the first word-embedding family in the local corpus. It comes from the official fastText "Word vectors for 157 languages" release (Grave, Bojanowski, Gupta, Joulin, Mikolov, LREC 2018).

The downstream corpus already has Stanford GloVe at 64-bit (`glove_300d`, `glove_50d`), so this is a new source in a known modality, not a new modality. GloVe is printed with 5 significant digits and a variable number of decimals. fastText cc is printed with exactly 4 decimals, a low-cardinality decimal lattice. Strict v2 places this family far from every wired family (STRONG).

## Source and rights

- Source: `https://dl.fbaipublicfiles.com/fasttext/vectors-crawl/cc.<lang>.300.vec.gz`, all 158 language codes linked from `https://fasttext.cc/docs/en/crawl-vectors.html` (the page says "157 languages" but links 158 codes).
- Objects: S3 objects last modified 2019-01-18. The per-language S3 multipart ETag and total content length are pinned in `scripts/languages.tsv`. Every ranged 206 response must report both.
- Download: 158 ranged GETs of the first 2 MiB of each file (331,350,016 bytes) instead of about 89 GB of full files. No language needed the 1 MiB extension step.
- Payload identity: the decoded-slice sha256 (header + 2,000 rows) is recorded per language and was pinned at authoring for ar, bo, en, ja, my, th, yo and zh.
- License: CC BY-SA 3.0. The page's License section reads "The word vectors are distributed under the Creative Commons Attribution-Share-Alike License 3.0." `download.sh` re-checks this sentence and that every pinned language is still linked.
- Safety: only the numeric components are emitted; the word strings are dropped.

## Shape and conversion

- One natural record is one language's published embedding matrix (up to 2,000,000 words x 300 dims, sorted by descending word frequency).
- The full matrices exceed the 1 GB cap, so each record is bounded to its first 2,000 rows: the 2,000 most frequent words, the same rule in every language (protocol rule 7).
- Each row's last 300 space-separated tokens are taken, so the word string cannot shift columns. Every token must match `-?\d+\.\d{4}` and is parsed with `float()` to its correctly rounded binary64 value, with no rescaling.
- Output: one sample per language, a row-major `2000 x 300` little-endian float64 matrix (4,800,000 bytes).
- Width: f64 is the exact parse of the published decimal text. Only 0.17% of the values are exactly representable in float32. An integer code would be a local remap and would not fit int16 for zh (|code| up to 82,416).
- Header rule: 300 dims and vocab >= 2,000. Large languages declare 2,000,000; small ones declare their own vocabulary (bo 77,425, nso 94,725, yo 151,125).

## Accepted output

- Primary series: `cc_word_vectors_f64`
- Samples: 158 (every linked language)
- Values: 94,800,000 (600,000 per sample)
- Bytes: 758,400,000
- Value range: -8.2416 (zh) to +5.5278 (tt); 119 of 158 languages stay within -2.3..+3.2
- Per-language SD: 0.038 (nso) to 0.167 (ja), median 0.063
- Distinct values per sample: 4,745 (dv) to 15,000 (ja), median 6,723
- Zeros: 92,576 (0.098%); 46,165 of them are `-0.0000` in the source and kept as -0.0
- f32-exact share: 0.00169
- Strict v2: STRONG
  - nearest family `tr_ood:dualcomb_ottt_clock_offset_f64`, fdist 0.4754, d_bf 0.023, c_top3 0.248
  - best_bf 5.52 (top op `zl.tokenize_numeric_sorted`), production gap +0.46%, mode share 0.0013
  - no redundant series, no sibling clones, no fill warnings

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py` passed with no warnings.
- **verify.sh:** I ran `bash staging/fasttext_cc_crawl_word_vectors_f64/verify.sh` myself and got `verify_ok samples=158 values=94800000 bytes=758400000 f32_exact_share=0.00169`. The verifier is a separate decoder (gzip.GzipFile readline, rsplit, integer code / 1e4) and compares every sample byte for byte. `build.sh` reads only local prefixes.
- **Bytes:** I read all 158 samples with struct.
  - Every value checked is on the 1e-4 lattice (0 off-lattice).
  - Per-language mean, SD and row-norm statistics are as listed above.
  - Leading rows are real tokens (en: `, the . and to of a`; ja: `の 、 。`) with exactly 301 tokens per line.
  - Related-language pairs (sh/hr, sh/sr, bs/hr, no/nn, ms/id) share no rows, and their same-position value matches are at chance level.
- **Interleave advisory (lag 3, ratio 0.252):** the warning comes from the screen, not the data.
  - On float values, the median |x[i]-x[i-L]| is flat for L = 1..6 on en, ja, dv and nso, and the three lag-3 phases have equal means and SDs.
  - The uint64 reinterpretation jumps between 3e16 and 9e18 as signs flip.
  - The only structure is per-dimension bias at stride 300, which is the natural row-major matrix layout (the same layout as the accepted VGGish frames x 128 matrices).
- **Rights:** I fetched the crawl-vectors page myself and confirmed the CC BY-SA 3.0 sentence and the 158 language links. CC BY-SA already appears in 69 accepted manifests. No credentials in any script.
- **Novelty:**
  - `novelty.py --terms` finds no local word-embedding family.
  - URL mode crashes on a malformed URL elsewhere in the repo. A manual grep of datasets/, attempts/ and reports/ for `fbaipublicfiles` and `fasttext` finds nothing outside this candidate's ledger row.
  - `--type learned_word_embedding`, `--instrument "fastText CBOW"` and `--archive dl.fbaipublicfiles.com` all return 0.
  - The only related family downstream is GloVe 64-bit, which Strict v2 does not place near this one.
- **Minor documentation note:** the README and builder summary give the largest distinct count as 13,464 (zh). The measured maximum is 15,000 (ja), and the numbers above are the measured ones.
