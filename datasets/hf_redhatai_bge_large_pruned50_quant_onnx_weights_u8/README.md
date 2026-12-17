# RedHatAI bge-large-en-v1.5-sparse: pruned + static uint8 MatMulInteger weight codes

Native uint8 weight codes of every quantized linear layer of the DeepSparse ONNX
export `RedHatAI/bge-large-en-v1.5-sparse` (formerly `neuralmagic/…`), a
Sparsify one-shot ~50% unstructured-pruned and statically quantized version of
`BAAI/bge-large-en-v1.5` (BERT-large encoder, 24 layers, hidden 1024).

- Source: <https://huggingface.co/RedHatAI/bge-large-en-v1.5-sparse>, revision
  `2751ac97d5c272ea9b845a095c194dfd815df7a3`
- One resource that matters: `model.onnx`, 431,097,315 bytes, LFS sha256
  `06ef7df1…4abb25` (plus the model card and config, ~12.5 KB, as evidence)
- License: MIT (`license: mit` in the pinned model card front matter; Hub tag
  `license:mit`; ungated). The base model is MIT as well. There is no separate
  LICENSE file in the repo. The card prose calls the base "bge-small-en-v1.5",
  a copy/paste slip: `config.json` and the tensor shapes are bge-large.

## What is collected

One series, `bge_large_sparse_matmul_weight_codes_u8`, 144 samples, 301,989,888
bytes. Each sample is one complete 2-D UINT8 graph initializer
`/encoder/layer.L/<proj>/MatMul.weight_quantized`, for L = 0..23 and proj in
query, key, value, attention-output dense ([1024, 1024]), intermediate dense
([1024, 4096]) and output dense ([4096, 1024]).

Each weight is input B of exactly one `MatMulInteger` node. That node's
`b_zero_point` is a scalar UINT8 initializer, and it is 128 for every tensor. The
build checks this binding and fails on any other value. The dequantized weight is
`(q - 128) * s`. The per-tensor scale `s` is folded into the fp32
`Add.bias_quantized.scale` that the graph multiplies in after the int32
accumulator and bias add. It is not collected.

The bytes are copied unchanged, in ONNX dims order `[K, N]` = `[input_feature,
output_feature]`, row-major. No 128 is subtracted and nothing is converted to
int8. Code 128 is an exact zero weight.

Byte structure of the realized build (all 144 tensors, `ingest_stats.json`):
- In 142 of the 144 tensors, 51.43% to 52.48% of the codes are exactly 128
  (median 51.44%). H0 ranges from 1.72 bits (some output-dense tensors) to
  4.76 bits; distinct codes per tensor range from 34 to 256.
- The other codes form a two-humped distribution with a hole around 128 left
  by magnitude pruning. H0 is about 2.3 to 4.1 bits.
- Two tensors are only lightly pruned: layer.0 attention key (6.3% code 128,
  H0 4.76) and layer.23 output dense (13.7%). They use the same zero point and
  lattice and come from the same export, so they are kept. Nothing is excluded
  by a statistical cut. `ingest_stats.json` lists the per-tensor zero-point
  share.

What is left out: fp32 embeddings, LayerNorm weights and scales, int32 biases,
the 336 scalar zero points, int64 shape constants, and the sibling bge-base and
bge-small sparse exports (same regime, so they would be clones).

## Decode

`scripts/onnx_pb.py` is a minimal pure-stdlib protobuf walker. It handles
varints, the four wire types, and packed or unpacked `TensorProto.dims`. It
reads the file through offset/length reads and never loads the whole file.
`scripts/bge_sparse_u8.py` builds the plan. The checks are:
- exactly 144 selected tensors, with the expected names and dims;
- inline `raw_data` whose length equals product(dims), with no `external_data`
  and no `int32_data` or other typed fields;
- no `sparse_initializer`;
- any `MatMul.weight_quantized` look-alike of another type or rank is fatal;
- exactly one consumer per tensor, as MatMulInteger input 1 of 4;
- a zero point of 128.

`build.sh` first runs a synthetic self-test. It covers both dims encodings,
1- to 3-byte length varints, zero-point binding, and seven rejection paths.

## Verify

`verify.sh` does the following:
- re-hashes `model.onnx` and re-derives the plan;
- checks the raw_data framing bytes (`0x4A` plus the length varint) in front of
  every payload;
- compares every sample byte for byte with the source;
- recomputes the statistics and the degeneracy guards (at least 32 distinct
  codes, no code above an 80% share, at least 1% of codes on each side of 128);
- rejects duplicate samples;
- checks the index fields and the manifest's `sample_count` and
  `total_size_bytes`.

## Novelty

The existing 8-bit nn_weights families are SmolLM2 Q8_0 GGUF, BitNet ternary
i8, and gpt-oss MXFP4 E2M1 codes and E8M0 scales. None of them is pruned on a
zero-point lattice.

The rejected `hf_xenova_whisper_small_onnx_matmulinteger_weights_u8` (dense
per-tensor QUInt8, bell-shaped, matched Parkes UWL) named "pruned/sparse" as
its retry condition. This export is that case.

Strict v2 (`tools/autocollect/zlsim.py gate`) on the full 144-sample build
returned verdict STRONG, not redundant, no sibling/fill/interleave warnings.
best_bf 2.168 (top op `zl.range_pack`), production gap −10.9%. Nearest family:
ADCP correlation magnitude u8 (fdist 0.239, d_bf 0.232, c_top3 0.216), then
RSTN SRS band B u8 and ADCP echo intensity u8 (fdist > 0.33).

## Scripts

`download.sh` uses a resumable curl (`-C -`, stall-based `--speed-limit`) and
pins sizes and sha256. It then runs `check`, which walks the protobuf and
validates the 144-tensor plan. `build.sh` and `verify.sh` use local files only.
Logs go to `$DATA_DIR/logs/<id>/`.
