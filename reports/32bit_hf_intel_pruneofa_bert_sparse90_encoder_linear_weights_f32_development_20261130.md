# Intel Prune-OFA 90% unstructured-sparse BERT-base encoder Linear weights float32 development

## Outcome

Accepted `hf_intel_pruneofa_bert_sparse90_encoder_linear_weights_f32` from the
commit-pinned Intel Prune-Once-for-All 90% unstructured-sparse BERT-base-uncased
checkpoint on the Hugging Face Hub.

This is the first local or downstream family of unstructured magnitude-pruned
network weights. Existing 32-bit weight families (`hf_timm_resnet18_conv_f32`,
`deepmind_gencast_checkpoint_f32`, downstream `gencast_*_weight_f32`) are dense.
Here each tensor is a native float32 matrix with exactly 90% hard zeros (the
pruning mask) and 10% trained weights. The zlsim breadth gate measured OK: the
nearest family is `downstream:h1_x33` at distance 0.086. Dense weight families
are not the nearest neighbours. The novelty is new content in a known modality
(f32 network weights), not a new modality.

## Source and rights

- Source: `Intel/bert-base-uncased-sparse-90-unstructured-pruneofa`, revision
  `57026fb76735296fb3ac0d6e9dc179af90fec55c`
- File: `pytorch_model.bin`, 440,512,293 bytes, SHA-256
  `5e36a958e929f39ce58132dd48a322690963fe7ab7d779688c615b3faaf517ac`
- Method: Zafrir et al., *Prune Once for All: Sparse Pre-Trained Language
  Models*, arXiv:2111.05754 (2021)
- License: Apache-2.0

The pinned model card (7,152 B, sha256-pinned) has YAML front matter
`license: apache-2.0`, and its details table reads `| License | Apache 2.0 |`.
The Hub API for the pinned revision reports `cardData.license = apache-2.0`
and the repository is neither gated nor private. `download.sh` re-asserts all of these.
Only trained parameters are emitted; no training text is included.

## Shape and conversion

Each natural record is one complete encoder Linear weight tensor, row-major
`[out_features, in_features]`. The 72 records are 12 layers × {query, key,
value, attention.output.dense} at 768×768 (589,824 values) plus
{intermediate.dense 3072×768, output.dense 768×3072} at 2,359,296 values.

`scripts/pruneofa.py` reads the ZIP central directory and requires all 209
members to be stored uncompressed. It CRC-checks every member and cross-checks
torch's ZIP64 trailer against the classic EOCD. It parses `data.pkl` with a
restricted Unpickler whose whitelist is OrderedDict, a `_rebuild_tensor_v2`
stub and torch Storage tags. It requires FloatStorage, the expected shape and a
contiguous row-major stride, then writes each tensor's numel float32 elements
little-endian, bit-exact, including both signed zeros.

Embeddings, position_ids, LayerNorm, biases, pooler, pre-training heads, and the
85%/block-pruned/DistilBERT/BERT-large sibling checkpoints are excluded.

## Accepted output

- Primary samples: 72 (48 × 589,824 values, 24 × 2,359,296 values)
- Primary values: 84,934,656
- Primary bytes: 339,738,624
- Median sample: 589,824 values
- Zero values: 76,441,154 (overall 0.8999996; per sample 0.899999–0.900000)
- Negative-zero share of zeros per sample: 49.6–50.3%
- Nonzero |w|: per-sample median 0.072–0.125, per-sample minimum 0.0026–0.045
  (median 0.020), maximum 6.64 (late-layer output.dense)
- Distinct sample SHA-256: 72

## Judge checks

- `gate.py` PASS with no warnings. I ran `verify.sh` myself and it succeeded:
  every sample is byte-identical to its source tensor, unique, finite,
  nonconstant and 0.900±0.002 sparse, and the manifest totals match.
- I independently re-derived all 72 samples with stdlib `zipfile` (CRC-checked)
  plus `pickletools` key→storage mapping, not the recipe's parser. There were 0 mismatches.
- `struct` inspection of 9 samples across layers and sublayers:
  - The values are genuine float32. Among nonzeros the low 16 bits are zero in ≤0.003% of values, the LSB is set in ~50%, and ~99.6% of nonzero bit patterns are distinct.
  - The pruning is unstructured: per-row zero fraction runs 0.45–1.00 around a 0.900 mean.
  - Samples are not near-duplicates. Adjacent-layer masks co-occur at 0.0105–0.0119 against 0.0100 expected, same-layer Q/K at 0.019, and no nonzero values are shared.
- I checked rights from the pinned card and the Hub API JSON. build.sh and verify.sh contain no network calls and no script contains credentials.
- Zero dominance: no fill warning was raised, but only because the zeros split
  into +0.0 and -0.0. They are the documented pruning mask (the model card says
  "90% Sparse"), the defining property of the material, not fill or no-data.
- novelty.py: no URL, term or downstream match beyond this staging recipe. The
  nn_weights type holds only dense or ternary families.
