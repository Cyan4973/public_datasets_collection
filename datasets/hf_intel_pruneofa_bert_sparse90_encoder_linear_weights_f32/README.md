# Intel Prune-OFA 90% unstructured-sparse BERT-base encoder Linear weights (float32)

Source: [`Intel/bert-base-uncased-sparse-90-unstructured-pruneofa`](https://huggingface.co/Intel/bert-base-uncased-sparse-90-unstructured-pruneofa),
pinned at revision `57026fb76735296fb3ac0d6e9dc179af90fec55c`, file
`pytorch_model.bin` (440,512,293 B, LFS sha256 `5e36a958…f517ac`).
Method: Zafrir et al., *Prune Once for All: Sparse Pre-Trained Language
Models* (arXiv:2111.05754). Teacher distillation plus gradual magnitude
pruning to 90% unstructured sparsity.

## License

Apache-2.0. The pinned model card front matter reads `license: apache-2.0`, and
its details table says `| License | Apache 2.0 |`. Hub API `cardData.license`
for the pinned revision is `apache-2.0`, and the repository is neither gated nor private.
`download.sh` re-asserts all three facts.

## What is collected

There are 72 samples, one complete encoder Linear weight matrix each. They cover 12 layers ×
{`attention.self.query`, `attention.self.key`, `attention.self.value`,
`attention.output.dense`, `intermediate.dense`, `output.dense`}.

| sublayer | shape | values |
|---|---|---|
| query / key / value / attention.output.dense | 768 × 768 | 589,824 |
| intermediate.dense | 3072 × 768 | 2,359,296 |
| output.dense | 768 × 3072 | 2,359,296 |

That totals 84,934,656 float32 values (339,738,624 bytes). The `source_field` of each
sample in `samples.jsonl` is its exact state_dict key.

**Two tensor sizes.** Attention projections and FFN projections differ in size.
This is the natural record shape of the material, and nothing is resized or
sharded. Median sample is 589,824 values.

**Excluded:** embeddings (dense, not pruned to the same regime), position_ids,
LayerNorm, all biases, pooler, pre-training heads. Also excluded: the sibling
Intel checkpoints, each a different regime or with different licensing.
These are 85% sparsity, 1×4 block pruning, DistilBERT, and BERT-large (the last
has no license tag). Only bert-base is taken, so the family is one model,
one pruning run, and one sparsity level.

## Dominance of zeros

About 90% of every sample is exactly 0.0 (realized per-sample zero fraction
0.899999–0.900000). The zeros are the pruning mask, the defining property of
unstructured-sparse weights, and not fill or no-data. They are preserved
because a compressor for sparse checkpoints must model the mask positions.
The remaining ~8.49 M nonzero values (84,934,656 − 76,441,154 zeros) are
genuine trained weights. (The gate run on the realized output raised no
dominance warning, but the property is real and disclosed here.)

Realized nonzero statistics over the 72 samples: per-sample median |w| is
0.072–0.125, and max |w| reaches 6.64 (FFN `output.dense` in late layers).
Per-sample min |nonzero| ranges from 0.0026 to 0.045 (median 0.020). So there
is **no** hard magnitude gap in every tensor. Pruning was gradual, and
distillation kept training the surviving weights under a fixed mask, so some
survivors drifted toward zero. The author-phase probe of the layer-0 query
tensor alone (min |w| ≈ 0.044) overstated the gap.

The zeros come in two bit patterns. In each sample 49.6–50.3% of the zeros are
`-0.0` (0x80000000) and the rest `+0.0`. The mask multiply kept the sign of the
pruned weight. Both patterns are kept bit-exact, and the per-sample count is
recorded as `negative_zero_count` in the index.
No existing corpus family holds this regime. Dense float32 weights (timm
ResNet-18, GenCast, …) are noise-like and do not have exact zeros.

## Decode path (pure stdlib, no torch)

`scripts/pruneofa.py`:

1. Read the ZIP end-of-central-directory record and the central directory. torch writes
   local headers with the data-descriptor flag (sizes 0), so sizes and CRC-32
   are taken from the central directory. Every member must be *stored*. Data
   offset = local header offset + 30 + name length + extra length. All
   sizes and offsets fit 32-bit fields. The 76-byte ZIP64 EOCD record and
   locator that torch always appends are accepted only when they agree with
   the classic EOCD.
2. Parse `archive/data.pkl` with a restricted `pickle.Unpickler`. `find_class`
   allows only `collections.OrderedDict`, `torch._utils._rebuild_tensor_v2`
   (mapped to a stub that records storage/offset/shape/stride) and
   `torch.*Storage` (mapped to type tags). Anything else raises.
   `persistent_load` accepts only `('storage', <type>, key, location, numel)`.
   Python runs with `-I`.
3. Select the 72 keys by regex. Require `FloatStorage`, the expected shape,
   a row-major contiguous stride, and a storage member size of numel×4. Read the
   tensor's numel float32 elements at its storage offset and write them as
   little-endian float32. The storage is already little-endian float32, so the
   output is bit-exact.

The selftest (run by `build.sh`) builds a synthetic torch-style ZIP with a
hand-assembled protocol-2 pickle and checks the round trip. It also checks
that an `os.system` global is refused.

## Scripts

- `download.sh` fetches the Hub API revision JSON (semantic license/LFS checks),
  then the model card and config.json (size + sha256 pinned). It then fetches the checkpoint
  with resumable `curl -C -` and checks its size and sha256. Finally it runs `pruneofa.py validate`:
  CRC of all 209 members, 72 selected tensors, and a zero fraction of 0.900±0.002 for each.
  Expected download is about 440.53 MB.
- `build.sh` runs the selftest, then writes the samples, `samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-derives the selection from the checkpoint. Every sample must be
  byte-identical to its source tensor and must not duplicate another sample. It also re-checks finiteness,
  nonconstancy, zero fraction 0.900±0.002, min |nonzero| > 0, the index min/max,
  and the manifest `sample_count` / `total_size_bytes`.
