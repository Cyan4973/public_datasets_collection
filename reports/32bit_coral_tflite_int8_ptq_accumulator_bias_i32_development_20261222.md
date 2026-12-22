# Coral TFLite int8 PTQ accumulator-bias int32 development

## Outcome

Accepted `coral_tflite_int8_ptq_accumulator_bias_i32`, built from the immutable commit `104342d2d3480b3e66203073dac24f4e2dbb4c41` of `google-coral/test_data`.

The recipe collects the int32 layer biases that the TensorFlow Lite converter writes during full-integer post-training quantization with int8 per-channel weights. Each bias is stored on the accumulator lattice of its layer and channel: `b_q[c] = round(b[c] / (input_scale * weight_scale[c]))`. Neither the local nor the downstream corpus has an integer quantized-bias family at any width. The closest neighbours are the float32 NN biases downstream (`dino_mlp_bias`, `gpt2_attn_bias`) and the int32 Stockfish PSQT weights.

## Source and rights

- Source: `https://raw.githubusercontent.com/google-coral/test_data/104342d2.../<path>`. There are 22 `.tflite` files, each pinned by exact size and git blob SHA-1 in `sources.tsv`.
- Downloaded model bytes: 178,148,060.
- License: Apache-2.0. The repository `LICENSE` is the Apache 2.0 text (SHA-256 `f9946796a8a5bd5981565142fa42e3b0cc36aef6f80e86beaf5905b3c0fef1b5`, pinned and re-checked by `download.sh`). The repository page also declares Apache-2.0.
- The repository `COPYRIGHT` file (SHA-256 `ed11966e8384c477c89f13f1ef06f3d68a634efc6ea2f9b3f12f170ad7e62e87`) lists third-party licenses only for test images and names no model file. The committed models therefore fall under the repository's Apache-2.0 grant.

## Shape and conversion

- **Natural record:** one model file, i.e. one trained network. A sample is that network's complete set of INT32 bias tensors, in subgraph-0 stored operator order and output-channel order within each tensor.
  - For CONV_2D, DEPTHWISE_CONV_2D and FULLY_CONNECTED the bias is `input[2]`. For TRANSPOSE_CONV it is `input[3]`.
  - Opcodes resolve as `max(deprecated_builtin_code, builtin_code)`.
  - Single bias tensors hold 16-1,280 values and are not independent records. This matches the accepted imatrix precedent: one file per model, small per-tensor vectors concatenated.
- **Conversion:** values are copied unchanged as little-endian int32 by a pure-stdlib flatbuffer reader. Weights, shape tensors and other int32 constants are never read.
- **Selection rules:**
  - R1: single-subgraph TFL3 file.
  - R2: int8 per-channel conv weights and a non-empty int32 bias.
  - R3: each bias scale equals `input_scale * weight_scale[c]` within 1e-5. The observed worst relative error is about 6e-8 in every model.
  - R4: at least 1,000 values per model.
  - R5: at least one value outside ±32767.
  - R6: drops models that are byte-identical copies of a kept network.
  - R6b: drops same-layout re-calibrated copies with a median relative difference below 1e-3.
- **Excluded upstream:** the uint8 per-tensor TF1 `_quant` models (a different regime, and hollow at 32 bits), the QAT model, the automl traffic model and the EdgeTPU-compiled copies.

## Accepted output

- Pinned files downloaded: 22. Kept networks: 15.
- Excluded: 7.
  - `keras_lstm_mnist_ptq` (R4/R5, 10 values).
  - `keras_post_training_unet_mv2_256_quant` (R6, 99.98% shared).
  - `tfhub_tf1_popular_us_products_ptq_fc_split` (R6, 100% shared).
  - The 3 `posenet_*_16_quant_decoder` files (R6, contained in bodypix).
  - `tf2_mobilenet_v1_1.0_224_ptq` (R6b, median relative difference 5.8e-5).
- Primary samples: 15.
- Primary values: 468,631. Primary bytes: 1,874,524.
- Minimum sample: 7,230 values (bodypix). Median sample: 25,826 values. Maximum sample: 79,686 values (efficientdet_lite3x).
- Range: -929,454,400 to 388,951,936. Overall, 9.66% of values are outside ±32767; per model the share runs from 4.0% to 55.1%.
- Aggregate SHA-256 of the per-sample SHA-256 values: `0cad2a91389fd95f90847101dc5736c13a55dc15b7b21cc3fbc53e6d6e69d282`.
- Strict v2: OK. The nearest family is `tr_ood:bruker800_1h_zg30_fid_i32` at fdist 0.2526, d_bf 6.8%, c_top3 11.4%; gap_pct is -0.1. No redundant-series, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh`. It re-decodes all 22 downloads, re-derives every decision, and matches every sample byte, every index row and the manifest counts.
- **Local build:** `build.sh`, `coral_bias.py` and `tflite_bias.py` make no network calls. No script contains credentials.
- **Independent parser:** I wrote a separate minimal flatbuffer walker under `/tmp/autocollect/`. It reproduced all 15 samples byte-for-byte.
- **Distributions:**
  - The log2|x| bulk sits at 2^9-2^15, with a rare tail out to 2^29.
  - Signs are mixed, and 50-94% of each sample's values are distinct.
  - Zeros are at most 25% (EfficientDet heads), well below the fill threshold.
  - Storage is native int32 and is not hollow.
- **Duplicate checks across kept models:** I searched every pair for equal, near-equal and proportional (constant-rescaled) tensors.
  - The only matches are exact zero-filled or small shared tensors, at most 1.2% (between the two movenet models).
  - The identical extremes in efficientdet_lite3/lite3x and in mobilenet_v2/movenet_lightning come from a few dead stem channels: 5 of 32 and 7 of 32 positions are equal, and everything else differs.
- **Rights:** I read the downloaded LICENSE (Apache-2.0 text, hash matches) and COPYRIGHT (image carve-outs only), and confirmed Apache-2.0 on the repository page.
- **Novelty:**
  - `novelty.py --type/--instrument/--archive` returns 0 matches.
  - `novelty.py --url` crashes on github.com URLs because of an unrelated recipe's bracketed URL. As a fallback, I queried the raw.githubusercontent.com/google-coral URL and grepped `datasets/`, the registry, the ledger and downstream le-u32: no TFLite or Coral match.
- **Volume:** 1.87 MB is small, but it is the whole eligible population of the documented source, and about 148 of 1,350 accepted families are under 3 MB. The five EfficientDet-Lite variants hold 59% of the values. They are distinct networks with no shared or near-duplicate tensors.
