# RedHatAI bge-large-en-v1.5-sparse uint8 MatMulInteger weight-code development

## Outcome

Accepted `hf_redhatai_bge_large_pruned50_quant_onnx_weights_u8`. It holds the native uint8 weight codes of every quantized linear layer in the DeepSparse ONNX export `RedHatAI/bge-large-en-v1.5-sparse`. That export was made with Neural Magic Sparsify: one-shot ~50% unstructured pruning plus static per-tensor asymmetric uint8 quantization of BAAI bge-large-en-v1.5 (BERT-large encoder, 24 layers, hidden size 1024).

The family is new content in a known modality, quantized NN weights at 8 bits. The existing 8-bit weight families are:
- SmolLM2 Q8_0 GGUF (block absmax)
- BitNet ternary i8
- gpt-oss MXFP4 codes and E8M0 scales

None of them is pruned on a zero-point lattice. The rejected `hf_xenova_whisper_small_onnx_matmulinteger_weights_u8` (dense, bell-shaped, a Parkes UWL clone) named "pruned/sparse" as its retry condition, and this export is that case.

## Source and rights

- Source: <https://huggingface.co/RedHatAI/bge-large-en-v1.5-sparse>, revision `2751ac97d5c272ea9b845a095c194dfd815df7a3`
- Resource: `model.onnx`, 431,097,315 bytes, LFS sha256 `06ef7df1f83b2a9e0817ae9e9729abbe5e8b1d0cb6028aa49ab05141eb4abb25`. The model card (11,822 bytes) and config.json (742 bytes) are also fetched and sha256-pinned.
- License: MIT. The pinned card front matter says `license: mit`, and download.sh fails if that line is missing. The HF API returns `cardData.license = mit` and the tag `license:mit`, with gated=False and private=False. The base model BAAI/bge-large-en-v1.5 is MIT as well.
- Upstream flaw: the card prose names bge-small as the base, and `base_model` points to the repo itself. `config.json` (`_name_or_path` BAAI/bge-large-en-v1.5, 24 layers, hidden size 1024, intermediate size 4096) and the tensor shapes show it is bge-large. The manifest records this.

## Shape and conversion

- One natural record is one complete 2-D UINT8 graph initializer `/encoder/layer.L/<proj>/MatMul.weight_quantized`.
- Shapes:
  - [1024,1024] for query, key, value and attention-output dense
  - [1024,4096] for intermediate dense
  - [4096,1024] for output dense
- A pure-stdlib protobuf walker (`scripts/onnx_pb.py`) finds the graph, initializers and nodes. It accepts packed or unpacked dims and reads by offset, never loading the whole file.
- The plan requires:
  - exactly 144 tensors with the expected names and dims
  - inline raw_data of length product(dims), with no external_data and no typed fields
  - no sparse_initializer
  - no look-alike weight tensor of another dtype or rank
  - exactly one consumer per weight, as MatMulInteger input B of 4 inputs
  - a scalar UINT8 b_zero_point initializer equal to 128
- raw_data is copied unchanged in ONNX [K,N] row-major order. Nothing is subtracted or dequantized.
- Excluded:
  - fp32 embeddings, LayerNorm weights and scales
  - int32 biases
  - the 336 scalar uint8 zero points
  - int64 shape constants
  - the sibling bge-base and bge-small exports, which would be clones

## Accepted output

- Series: `bge_large_sparse_matmul_weight_codes_u8` (primary, native_numeric, uint8)
- Samples: 144, one per linear layer, covering 24 layers × 6 projections
- Primary values and bytes: 301,989,888, which is 70.1% of the download
- Sample sizes: 96 × 1,048,576 and 48 × 4,194,304; median 1,048,576
- Code-128 (zero-weight) share:
  - 0.5144–0.5248 in 142 of the 144 tensors (median 0.5144)
  - layer.0 attention key: 0.0633
  - layer.23 output dense: 0.1372
  - both of those are kept
- H0 is 1.72–4.76 bits per tensor, with 34–256 distinct codes
- Strict v2: STRONG.
  - best_bf 2.168, top op `zl.range_pack`, gap −10.9%
  - nearest family: local ADCP correlation magnitude u8, with fdist 0.239, d_bf 0.232 and c_top3 0.216
  - no redundant, sibling, fill or interleave flags

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run by me, passed in 9.4 s. It re-hashes the file, re-derives the plan, checks the raw_data framing, compares every byte with the source, recomputes the statistics, rejects duplicates and checks the manifest totals.
- Independent byte check: I searched model.onnx (via mmap, without the recipe's parser) for the TensorProto name key of layer.5 attention value and of layer.17 output dense. Each name occurs exactly once. The payload after `0x4A` and the length varint matches the sample files exactly. Two zero-point initializers decode as `10 02` (UINT8), no dims, and `4a 01 80`, i.e. 128.
- Histograms:
  - Attention tensors: 51.44% of codes at 128, ±1..±5 nearly empty (0.01–0.07% each), so the magnitude-pruning hole is real; the bulk lies at |q−128| ≥ 6 with std 12–31.
  - Output-dense tensors: narrow scale (std 1.2–3.5), so the hole collapses into ±1.
  - Every tensor has one code at 0 or 255, which fits absmax-symmetric scaling.
  - None of this looks like a proxy or degenerate data.
- Pruning structure: the number of zeros in groups of 4 follows Binomial(4, 0.51) both along N and along K, so the pruning is unstructured rather than N:M. Row zero shares range from 0.13 to 0.97, which reflects real input-feature importance structure.
- Near-duplicates: q5 vs k5 and q5 vs q6 agree on 27% of codes, which is chance level, and only 0.6% of positions hold the same non-zero code. All 144 sha256 values are distinct.
- Rights: I read the local pinned card and queried the HF API live (sha equals the pin, MIT, ungated) and checked the base model license (MIT). The scripts contain no credentials and the data contains no personal data.
- Novelty: novelty.py found no prior collection of this source. I ran it through a /tmp wrapper because the tool crashes on another recipe's malformed URL under Python 3.14. The `--type nn_weights` and `--archive huggingface.co/redhatai` checks show only different-width or different-format relatives.
- Minor documentation note, not blocking: the README's "two-humped with a hole around 128" fits the attention and intermediate tensors. In the output-dense tensors the hole collapses into ±1 because their quantization scale is coarse.
