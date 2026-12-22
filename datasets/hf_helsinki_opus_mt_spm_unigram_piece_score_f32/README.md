# Helsinki-NLP OPUS-MT SentencePiece unigram piece log-probabilities (float32)

Each OPUS-MT translation model on the Hugging Face Hub (`Helsinki-NLP/opus-mt-*`)
ships a `source.spm` file: a SentencePiece **unigram** tokenizer model trained on
the source side of the OPUS training data. Its protobuf `ModelProto` holds one
`SentencePiece` message per vocabulary piece, and each message has a `score`
field. That field is the fitted natural-log unigram probability, stored as a
protobuf `fixed32` IEEE-754 float. This recipe emits those scores verbatim, one
sample per tokenizer, in stored piece order.

## Scope

- Population (2026-12-21 listing): the Helsinki-NLP repos named `opus-mt-*`.
  - Excluded: `opus-mt-tc-*` (the newer Tatoeba-Challenge "tc-big" generation)
    and `opus-mt-synthetic-*`.
  - Kept only repos that are non-gated and declare `cardData.license`
    `apache-2.0` or `cc-by-4.0`.
  - That gives 1,337 repos. Of those, 1,328 have a plain git-blob
    `source.spm`; 2 caenes/eo repos store it in LFS and are dropped.
  - Deduplicated by git blob SHA-1: 2 duplicates, leaving 1,326 unique
    tokenizers.
- Bounded subset: sorted by repo id, every 3rd row (offset 0), giving
  **442 models** and about 345.6 MB of download.
  - All 442 declare `license: apache-2.0`.
  - Many OPUS-MT models use a 32,000-piece vocabulary, but sizes vary across
    models. The expected primary output is about 12-15M values, roughly
    50-60 MB. The realized figures are recorded after the build.
- `pinned_repos.tsv` pins the repo id, commit revision, license, byte size and
  git blob SHA-1 of every file. `discover.sh` documents how that list was
  resolved; only the author runs it, and it is not part of download, build or
  verify.

## Decode

The parser is pure-stdlib Python (`scripts/opus_spm.py`). It walks the protobuf
wire format as follows:

- Top-level field 1 (wire type 2) is a `SentencePiece` submessage. Inside it:
  - field 2 (wire type 5) is the score; its 4 raw bytes are copied unchanged;
  - field 1 is the piece string (skipped);
  - field 3 is the type.
- Top-level `trainer_spec` (2), `normalizer_spec` (3), `self_test_data` (4) and
  `denormalizer_spec` (5) are skipped. `trainer_spec` carries floats of its own,
  so no float outside a piece message is ever emitted. It is read only to check
  `model_type == UNIGRAM` and `vocab_size == piece count`.
- Special pieces (`<unk>`, `<s>`, `</s>`) are stored by SentencePiece with score
  0.0 and stay in their stored positions, normally the first 3 values. After
  them, the NORMAL pieces follow in descending score order, from about -3 to
  about -18. Nothing is sorted, delta-coded or otherwise transformed.
- `selftest` covers synthetic `ModelProto`s with:
  - reordered fields, unknown fields, and a missing score;
  - float-bearing trainer and normalizer specs that must be ignored;
  - negative cases: BPE model type, too few pieces, truncated input, NaN score.

## Validation

- `download.sh` checks every file against its pinned size and git blob SHA-1,
  then runs the semantic checks:
  - a UNIGRAM model with at least 1000 pieces;
  - finite scores, with NORMAL scores never positive;
  - NORMAL scores not degenerate.

  It also fetches the model card at the pinned revision and requires its YAML
  front matter to declare the pinned license.
- `verify.sh` re-decodes each file with a separate generic protobuf walker and
  requires the result to be byte-identical to the sample. It also re-checks:
  - provenance, license and index fields;
  - min/max against the stored f32 values;
  - finiteness, non-degeneracy, unique sample hashes and the floors;
  - manifest `sample_count` and `total_size_bytes`.

## Notes / risks

- `target.spm` is the target-side sibling tokenizer: the same regime with a
  different language. It is deliberately not collected.
- Within a sample, the series is monotone non-increasing after the special
  pieces. That is the natural stored order of a SentencePiece model, kept as-is.
- Some older `opus-mt-xxx-yyy` repos with 3-letter codes were trained by the
  Tatoeba-Challenge workflow of OPUS-MT-train. They use the same SentencePiece
  unigram trainer and the same score semantics.
