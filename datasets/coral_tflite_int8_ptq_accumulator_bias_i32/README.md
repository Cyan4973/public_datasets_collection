# Coral int8 per-channel PTQ TFLite models: int32 accumulator-unit biases

Source: [google-coral/test_data](https://github.com/google-coral/test_data) at
commit `104342d2d3480b3e66203073dac24f4e2dbb4c41` (2021-07-26, default-branch
head). License: Apache-2.0 (repository `LICENSE`, SHA-256 pinned and
re-checked by `download.sh`). The repository `COPYRIGHT` file lists
third-party licenses for test images only; no model file is carved out.

## Material

Full-integer post-training quantization in the TensorFlow Lite converter
stores every conv / depthwise / fully-connected layer bias as INT32 on the
accumulator lattice of its int8 x int8 product:
`b_q[c] = round(b[c] / (input_scale * weight_scale[c]))`. With per-channel
weight scales, magnitudes jump by orders of magnitude between layers and
channels. On the probed models about 6% of values are outside int16, down to
-9.05e8. The recipe checks that every bias tensor's stored scale equals
`input_scale * weight_scale[c]` (rule R3), which confirms the accumulator-unit
semantics. On the probes the worst relative error was about 6e-8.

One series, `tflite_int8_ptq_conv_fc_bias_i32`: native little-endian int32,
stored values unchanged.

## Natural record

One sample is one model file, i.e. one trained network. The sample holds that
network's complete bias set: the INT32 bias tensors of its CONV_2D,
DEPTHWISE_CONV_2D, FULLY_CONNECTED and TRANSPOSE_CONV operators, in
subgraph-0 stored operator order. Within a tensor the order is output-channel
order. This follows how quantized weight files are treated elsewhere in the
corpus: one file = one trained network = one record. It is not a
concatenation of independent records (protocol rules 8/29-30). The per-layer
bias tensors are not independent objects: they are parameters of one jointly
trained and jointly calibrated network, and many have under 1,000 values
(16-1,280 channels). So the recipe does not split per tensor, and it does not
merge networks.

Bias input index: input[2] for CONV_2D / DEPTHWISE_CONV_2D / FULLY_CONNECTED.
For TRANSPOSE_CONV it is input[3], because the operator's inputs are
`[output_shape, weights, input, bias]` and its input[2] is the activation, not
a constant. Shape tensors and other int32 constants are never read. Opcodes
resolve as `max(deprecated_builtin_code, builtin_code)`.

## Population and rules

`probe.py` range-probed every non-EdgeTPU `.tflite` in the repository (43
top-level, `automl_video_ondevice/traffic_model`, 4 `posenet/` decoders). It
classified them from tensor metadata only. The uint8 per-tensor TF1-era
`_quant` models (and `ssdlite_mobiledet_coco_qat`, `traffic_model`) are a
different quantization regime and are not downloaded. EdgeTPU copies are
compiled custom-op blobs and are skipped. The 22 int8 per-channel files are
all downloaded (`sources.tsv`, 178,148,060 bytes). `build.sh` then applies the
following rules:

- R1: the file parses as a single-subgraph TFL3 flatbuffer.
- R2: every selected op has INT8 weights. CONV_2D / DEPTHWISE_CONV_2D need one
  scale per output channel. The bias is INT32 with a non-empty buffer.
- R3: the bias scale is `input_scale * weight_scale[c]` (relative error at
  most 1e-5).
- R4: the model has at least 1,000 bias values. This is expected to drop
  `keras_lstm_mnist_ptq`, which has one FC op.
- R5: at least one value is outside ±32767, so no member is hollow at 32 bits.
- R6: one sample per distinct trained network. Models are visited by value
  count (descending). A model is dropped when 50% or more of its bias values
  sit in ops whose bias-tensor bytes or int8 weight-tensor bytes already
  appear in a kept model. Probe evidence:
  - the three `posenet_*_16_quant_decoder` variants have byte-identical bias
    streams;
  - `bodypix_..._16_quant_decoder` contains all 31 posenet bias tensors plus
    3 head tensors, so bodypix is kept and the three posenet files are
    dropped.
  - It also drops `unet_mv2_256` (99.98% shared with `unet_mv2_128`) and
    `popular_us_products_ptq_fc_split` (100% shared).
- R6b: the same network re-calibrated. A model is dropped when its sequence of
  per-op bias-tensor sizes equals a kept model's and the median per-value
  relative difference `|x-y|/max(1,|y|)` is below 1e-3. This drops
  `tf2_mobilenet_v1_1.0_224_ptq`. It is the same trained MobileNet-v1 as the
  kept `mobilenet_v1_1.0_224_ptq_float_io_legacy`, converted with a different
  calibration: same 28 tensors and 11,945 values, a median absolute difference
  of 1, a median relative difference of 5.8e-5, and only 36% of values
  bit-equal. No other pair of kept models has the same layout.

Every decision and reason is written to
`filtered/<id>/model_decisions.json`, along with the per-model value count,
fraction beyond int16, and min/max. `verify.sh` re-decodes every download,
re-derives all decisions, and compares every sample byte, index row, and the
manifest counts. It rejects degenerate samples (fewer than 100 distinct values
or under 10% distinct), samples below the 1,000-value floor, and hollow
samples.

## Realized scope

22 downloaded models give 15 kept samples, 468,631 int32 values and
1,874,524 bytes. Per-model value counts: median 25,826, min 7,230, max 79,686.
7 models are excluded: `keras_lstm_mnist_ptq` (R4/R5, 10 values), and
`unet_mv2_256`, `_fc_split` and the three posenet decoders (R6), and
`tf2_mobilenet_v1` (R6b).

| model | bias tensors | values | beyond ±32767 | min | max |
|---|---:|---:|---:|---:|---:|
| `efficientdet_lite0_320_ptq` | 182 | 31,894 | 6.3% | -905,388,480 | 53,118,140 |
| `efficientdet_lite1_384_ptq` | 213 | 42,102 | 5.8% | -681,713,600 | 70,874,704 |
| `efficientdet_lite2_448_ptq` | 229 | 49,470 | 5.8% | -647,855,872 | 75,594,184 |
| `efficientdet_lite3_512_ptq` | 274 | 72,006 | 4.4% | -929,454,400 | 90,798,144 |
| `efficientdet_lite3x_640_ptq` | 274 | 79,686 | 4.9% | -929,454,400 | 90,798,144 |
| `keras_post_training_unet_mv2_128_quant` | 52 | 15,779 | 4.7% | -340,002,400 | 359,465,664 |
| `mobilenet_v1_1.0_224_ptq_float_io_legacy` | 28 | 11,945 | 14.1% | -30,201,820 | 262,638 |
| `movenet_single_pose_lightning_ptq` | 74 | 18,006 | 10.8% | -324,204,896 | 11,169,961 |
| `movenet_single_pose_thunder_ptq` | 74 | 29,838 | 8.1% | -3,634,440 | 4,267,211 |
| `tf2_mobilenet_v2_1.0_224_ptq` | 53 | 18,057 | 5.7% | -324,204,896 | 14,593,724 |
| `tf2_ssd_mobilenet_v1_fpn_640x640_coco17_ptq` | 84 | 25,826 | 55.1% | -366,957,568 | 13,666,940 |
| `tf2_ssd_mobilenet_v2_coco17_ptq` | 72 | 21,919 | 21.6% | -340,713,536 | 388,951,936 |
| `tfhub_tf1_popular_us_products_ptq` | 53 | 17,312 | 9.3% | -324,207,936 | 11,170,056 |
| `tfhub_tf2_resnet_50_imagenet_ptq` | 54 | 27,561 | 4.0% | -14,891,109 | 2,924,365 |
| `posenet/bodypix_mobilenet_v1_075_512_512_16_quant_decoder` | 34 | 7,230 | 19.7% | -4,584,443 | 211,039 |

## Caveats

- Small family: this is the whole eligible population of this source.
- Width use: most values fit in int16. In every model, 4-55% of values use the
  upper bytes (overall 9.7%), and extremes reach ±9.3e8.
- `tf2_mobilenet_v2` and `movenet_single_pose_lightning` share the exact
  minimum `-324,204,896`, and `popular_us_products` has `-324,207,936`. It
  probably comes from a channel with a tiny weight scale in a shared
  ImageNet-pretrained backbone (not investigated). It is a stored value, kept
  unchanged. Byte-identical tensor sharing among kept models is small: R6
  shared fractions are 1.2% (movenet_lightning), 0.2% (movenet_thunder) and 0
  for the rest.
- The networks share backbones (MobileNet, EfficientNet-Lite). Only
  byte-identical sharing is removed. Different trainings of the same
  architecture are kept as distinct networks.

## Run

```bash
bash staging/coral_tflite_int8_ptq_accumulator_bias_i32/download.sh
bash staging/coral_tflite_int8_ptq_accumulator_bias_i32/build.sh
bash staging/coral_tflite_int8_ptq_accumulator_bias_i32/verify.sh
```

The parser (`scripts/tflite_bias.py`) is pure stdlib. It was validated on a
synthetic flatbuffer covering opcode resolution, TRANSPOSE_CONV bias
placement, int32 non-bias constants, uint8 and per-tensor rejection, and
truncation. It also reproduces the scout's counts: efficientdet_lite0 has 182
tensors / 31,894 values, and tf2_mobilenet_v2 has 53 / 18,057.
