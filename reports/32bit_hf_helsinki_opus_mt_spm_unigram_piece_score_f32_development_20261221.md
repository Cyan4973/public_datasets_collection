# OPUS-MT SentencePiece unigram piece-score float32 development

## Outcome

Accepted `hf_helsinki_opus_mt_spm_unigram_piece_score_f32`. It holds the fitted
unigram language-model log-probabilities of the source-side SentencePiece
tokenizers of the Helsinki-NLP OPUS-MT translation models.

This is the first tokenizer-parameter family in the corpus. The nearest existing
families are `tokens_t5_gutenberg` and `tokens_bert_gutenberg`, which are 16-bit
token-ID text streams, a different quantity. Another neighbour is
`hf_glm47_distillkit_top128_logprobs_bf16`: 16-bit LLM teacher next-token
log-probabilities, which are per-position model outputs rather than fitted
vocabulary parameters. Strict v2 measured the family STRONG: the nearest local
family is a Hi-C position series at fdist 0.616, with best_bf 3.55, top
operation `zl.delta_int`, and Transformer gap -0.89%.

## Source and rights

- Source: Hugging Face Hub, `Helsinki-NLP/opus-mt-*` repositories, with each
  `source.spm` fetched at a pinned commit revision.
- Population on 2026-12-21: `opus-mt-*` repos, excluding `opus-mt-tc-*` and
  `opus-mt-synthetic-*`.
  - Filters: non-gated, and `cardData.license` is apache-2.0 or cc-by-4.0.
    That leaves 1,337 repos.
  - 1,328 of them store `source.spm` as a plain git blob; 2 caenes/eo LFS
    repos are dropped.
  - Deduplicating by blob SHA-1 leaves 1,326.
  - Sorted by repo id, every 3rd row is kept: 442 repos.
- Downloaded bytes: 345,645,457 (sum of the pinned sizes). The checksum of
  `pinned_repos.tsv` is `6c2bbf3037cb43424ad361b287479e68e77796934bff4a81e21a97a2bcdcfb51`.
- License: Apache-2.0. All 442 pinned model cards declare `license: apache-2.0`
  in their YAML front matter at the pinned revision. `download.sh` and
  `verify.sh` both re-check this.

## Shape and conversion

Each natural record is one OPUS-MT `source.spm` file, a protobuf `ModelProto`.
A pure-stdlib walker visits the top-level field-1 `SentencePiece` submessages
and copies the 4 raw bytes of inner field 2 (fixed32 `score`), in stored order.
It skips `trainer_spec`, `normalizer_spec`, `self_test_data` and the
denormalizer, all of which carry their own floats. Nothing is sorted, rescaled
or delta-coded.

Each sample has two parts:

- 3 leading 0.0 values for `<unk>`, `<s>` and `</s>`, as stored by
  SentencePiece;
- the NORMAL pieces in SentencePiece's own descending-score order, from about
  -3 down to about -15 to -20 nats.

The tail includes the trainer's required-character ramp: a median 0.25% and a
maximum 5.9% of a sample.

`target.spm` holds the same regime for the other language and is deliberately
not collected.

## Accepted output

- Primary samples: 442 (150 distinct source languages)
- Primary values: 12,801,338
- Primary bytes: 51,205,352
- Minimum sample: 4,000 values
- Median sample: 32,000 values
- Maximum sample: 32,000 values
- Samples by values per sample:
  - 32,000: 358
  - 4,000: 27
  - 12,000: 9
  - other sizes between 6,586 and 31,832: 48
- Missing score fields: 0
- Non-zero special-piece scores: 0
- Increases within NORMAL scores: 0
- Aggregate SHA-256:
  `869beaa3eea8712aa6ed70b24c1dd3833554ed3b944febf0530d931994bcea0b`

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and it passes (442 verified, manifest match).
  It re-decodes every file with a separate generic walker and requires byte
  equality.
- **Third decode:** I wrote my own protobuf walker. It reproduced the en-fr,
  ja-es, eo-cs and zh-de samples byte-for-byte. Piece strings confirm the
  semantics (`▁the` -2.98, `,` -3.27, CJK tail characters about -19.96).
- **One generation process:** I surveyed all 442 files:
  - `model_type=UNIGRAM`, normalizer `nmt_nfkc`;
  - exactly 1 UNKNOWN and 2 CONTROL pieces;
  - `vocab_size` equal to the piece count;
  - character_coverage 1.0 in 430 files and 0.9995 in 12.
- **Bytes:**
  - Exponents span 2^1 to 2^4 with the full mantissa used, so the float32 is
    honest and not widened.
  - 23k to 31k distinct values per 32k sample; zeros are 0.01% of values.
  - Tokenizers that share a source language agree on at most 0.03% of values
    bit-for-bit, so there are no near-duplicates. Their curve shapes can be
    close (minimum mean absolute difference 0.004 nats).
- **Rights:** I grepped the front matter of all 442 cards (apache-2.0 in every
  one) and probed one card live (opus-mt-en-fr). No credentials are in any
  script, and piece strings are never emitted.
- **Novelty:**
  - `novelty.py --terms`, `--type`, `--instrument`, `--archive` and
    `--vocabulary` find no tokenizer-score family.
  - `--url` crashes on a stored corpus URL ('Invalid IPv6 URL'), so I grepped
    `datasets/`, `attempts/` and `pipeline/` by hand instead, with no hits.
  - Labeled `new_quantity`: sorted log-probability vectors already exist at
    16-bit, so this is not a new modality.
- **Volume note:** the full 1,326-tokenizer population (about 154 MB primary,
  about 1 GB download) would have fit the 5 GB cap. The every-3rd subset is
  deterministic and documented, 500 times the floor, and spans 150 source
  languages. The omitted repos would add mostly same-shape curves, so I accept
  this sizing.
