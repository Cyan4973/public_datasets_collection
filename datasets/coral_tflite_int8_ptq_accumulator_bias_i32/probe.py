#!/usr/bin/env python3
"""Author-time probe documenting how sources.tsv was resolved (not run by the
pipeline). For every non-EdgeTPU .tflite at google-coral/test_data@104342d2 it
fetches the first 4 KiB and a growing file suffix with curl range requests,
lays them into a sparse buffer of the true file size, and classifies the model
from its tensor/operator metadata only (TFLite converters write buffer data
first and the subgraph metadata at the end of the file).

Usage: python3 probe.py <path> <size> [<path> <size> ...]

Result recorded on 2026-12-22 (43 top-level CPU models + automl + posenet):
  int8 per-channel weights, int32 biases (downloaded; see sources.tsv):
    efficientdet_lite0/1/2/3/3x_ptq, keras_lstm_mnist_ptq,
    keras_post_training_unet_mv2_128/256_quant,
    mobilenet_v1_1.0_224_ptq_float_io_legacy, movenet lightning/thunder ptq,
    tf2_mobilenet_v1/v2_ptq, tf2_ssd_mobilenet_v1_fpn/v2_coco17_ptq,
    tfhub_tf1_popular_us_products_ptq(+_fc_split), tfhub_tf2_resnet_50_ptq,
    posenet/{bodypix_512_512, posenet_353_481, _481_641, _721_1281}_16_quant_decoder
  uint8 per-tensor weights (TF1 quantization-aware '_quant' era; not downloaded):
    deeplabv3_mnv2(_dm05)_pascal_quant, inception_v1..v4_quant,
    mobilenet_v1_{0.25_128,0.5_160,0.75_192,1.0_224}_quant,
    mobilenet_v1_1.0_224_l2norm_quant, mobilenet_v1_1.0_224_quant_embedding_extractor,
    mobilenet_v2_1.0_224{,_inat_bird,_inat_insect,_inat_plant}_quant,
    ssd_mobilenet_v1_coco_quant_{no_nms,postprocess}, ssd_mobilenet_v1_fine_tuned_pet,
    ssd_mobilenet_v2_{coco_quant_no_nms,coco_quant_postprocess,face_quant_postprocess},
    ssdlite_mobiledet_coco_qat_postprocess, automl_video_ondevice/traffic_model
  *_edgetpu.tflite copies: skipped (compiled edgetpu-custom-op blobs).
  invalid_models/model_invoking_error.tflite: 488-byte test fixture, skipped.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
import tflite_bias as tb  # noqa: E402

RAW = "https://raw.githubusercontent.com/google-coral/test_data/104342d2d3480b3e66203073dac24f4e2dbb4c41/"


def fetch_range(path: str, a: int, b: int) -> bytes:
    return subprocess.run(["curl", "-sSfL", "--max-time", "300", "-r", f"{a}-{b}", RAW + path],
                          check=True, capture_output=True).stdout


def classify(path: str, size: int) -> str:
    head = fetch_range(path, 0, min(4095, size - 1))
    tail_len = 1 << 20
    while True:
        tail_len = min(tail_len, size)
        tail = fetch_range(path, size - tail_len, size - 1)
        buf = bytearray(size)
        buf[:len(head)] = head
        buf[size - len(tail):] = tail
        try:
            a = tb.analyze(tb.parse_model(bytes(buf), read_buffers=False))
            break
        except tb.TFLiteError as exc:
            if tail_len >= size or tail_len >= 8 << 20:
                return f"unresolved ({exc})"
            tail_len *= 2
    kinds = sorted({p.split(":", 2)[2] for p in a["problems"]})
    return (f"bias_ops={len(a['ops'])} subgraphs={a['subgraph_count']} "
            f"{'ELIGIBLE' if not kinds else 'EXCLUDED ' + ','.join(kinds)}")


def main() -> None:
    args = sys.argv[1:]
    for path, size in zip(args[0::2], args[1::2]):
        print(path, classify(path, int(size)))


if __name__ == "__main__":
    main()
