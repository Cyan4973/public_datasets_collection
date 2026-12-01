#!/usr/bin/env python3
"""Build raw int16 stereo PCM samples from the validated Groove fill WAVs.

Local files only. One sample per fill WAV: the complete RIFF 'data' chunk,
interleaved L/R little-endian int16, unchanged. Writes the sample index and
per-run ingest statistics.
"""
import argparse
import array
import csv
import hashlib
import json
import operator
import os
import struct
import sys
import zlib

DATASET_ID = "magenta_groove_td11_drum_fills_pcm_i16"
SERIES_ID = "groove_td11_fill_pcm_s16_stereo"
EXPECTED_FMT = (1, 2, 44100, 176400, 4, 16)
# Fatal degeneracy thresholds (verify_samples.py applies the same ones).
MIN_DISTINCT = 1024
MAX_ZERO_FRACTION = 0.9     # fills often open with digital silence before the first hit
MAX_LR_EQUAL_FRACTION = 0.95
# Informational flags (recorded in the index, not fatal).
NEAR_SILENT_PEAK = 1000      # peak |x| below about -30 dBFS
CLIP_FLAG_FRACTION = 0.001   # more than 0.1 % of values at a rail
SILENCE_MAJORITY_FRACTION = 0.5  # more than half the values are exact zeros


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def data_chunk(data, label):
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        die("%s: not RIFF/WAVE" % label)
    p, fmt, pcm = 12, None, None
    while p + 8 <= len(data):
        cid = data[p:p + 4]
        size = struct.unpack_from("<L", data, p + 4)[0]
        if p + 8 + size > len(data):
            die("%s: truncated chunk %r" % (label, cid))
        if cid == b"fmt ":
            fmt = struct.unpack_from("<HHLLHH", data, p + 8)
        elif cid == b"data":
            if pcm is not None:
                die("%s: two data chunks" % label)
            pcm = data[p + 8:p + 8 + size]
        p += 8 + size + (size & 1)
    if fmt != EXPECTED_FMT:
        die("%s: fmt %r != %r" % (label, fmt, EXPECTED_FMT))
    if not pcm or len(pcm) % 4:
        die("%s: missing or misaligned data chunk" % label)
    return pcm


def stats(pcm):
    a = array.array("h")
    a.frombytes(pcm)
    if sys.byteorder != "little":
        a.byteswap()
    n = len(a)
    left, right = a[0::2], a[1::2]
    lo, hi = min(a), max(a)
    zeros = a.count(0)
    rails = a.count(32767) + a.count(-32768)
    lr_equal = sum(map(operator.eq, left, right))
    distinct = len(set(a))
    sumsq = sum(map(operator.mul, a, a))
    peak = max(abs(lo), abs(hi))
    return dict(
        value_count=n, frames=n // 2, min=lo, max=hi, peak_abs=peak,
        rms=round((sumsq / n) ** 0.5, 3),
        zero_fraction=round(zeros / n, 6),
        rail_fraction=round(rails / n, 6),
        lr_equal_fraction=round(lr_equal / (n // 2), 6),
        distinct_values=distinct,
        left_distinct=len(set(left)), right_distinct=len(set(right)),
    )


def sample_id_for(member):
    rel = member[len("groove/"):-len(".wav")]
    return rel.replace("/", "__")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selection", required=True)
    ap.add_argument("--wav-dir", required=True)
    ap.add_argument("--info-csv", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--stats-out", required=True)
    a = ap.parse_args()

    with open(a.selection, newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    with open(a.info_csv, newline="") as f:
        info = {"groove/" + r["audio_filename"]: r for r in csv.DictReader(f)
                if r["audio_filename"]}

    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(a.data_root, "index", DATASET_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(idx_dir, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith(".bin"):
            os.remove(os.path.join(out_dir, fn))

    index_rows, flagged = [], []
    total_bytes = total_values = 0
    for r in sorted(rows, key=lambda r: r["member"]):
        member = r["member"]
        path = os.path.join(a.wav_dir, member[len("groove/"):])
        data = open(path, "rb").read()
        if len(data) != int(r["uncompressed_size"]):
            die("%s: size %d != %s" % (path, len(data), r["uncompressed_size"]))
        if "%08x" % (zlib.crc32(data) & 0xFFFFFFFF) != r["crc32"]:
            die("%s: CRC-32 mismatch" % path)
        meta = info.get(member) or die("%s not in info.csv" % member)
        if meta["beat_type"] != "fill":
            die("%s: info.csv beat_type %r" % (member, meta["beat_type"]))
        pcm = data_chunk(data, member)
        st = stats(pcm)
        if st["min"] == st["max"]:
            die("%s: constant PCM" % member)
        if st["distinct_values"] < MIN_DISTINCT:
            die("%s: only %d distinct values" % (member, st["distinct_values"]))
        if st["zero_fraction"] > MAX_ZERO_FRACTION:
            die("%s: zero fraction %.3f" % (member, st["zero_fraction"]))
        if st["lr_equal_fraction"] > MAX_LR_EQUAL_FRACTION:
            die("%s: dual-mono (L==R on %.3f of frames)" % (member, st["lr_equal_fraction"]))
        flags = []
        if st["peak_abs"] < NEAR_SILENT_PEAK:
            flags.append("near_silent")
        if st["rail_fraction"] > CLIP_FLAG_FRACTION:
            flags.append("clipping")
        if st["zero_fraction"] > SILENCE_MAJORITY_FRACTION:
            flags.append("zero_majority")
        if flags:
            flagged.append((member, flags))
        sid = sample_id_for(member)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, sid + ".bin")
        tmp = os.path.join(a.data_root, rel) + ".tmp"
        with open(tmp, "wb") as f:
            f.write(pcm)
        os.replace(tmp, os.path.join(a.data_root, rel))
        row = dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID, sample_id=sid,
            sample_path=rel, numeric_kind="int", bit_width=16,
            endianness="little", element_size_bytes=2,
            sample_size_bytes=len(pcm), value_count=st["value_count"],
            channels=2, channel_order="interleaved_left_right",
            sample_rate_hz=44100, frames=st["frames"],
            duration_s=round(st["frames"] / 44100, 6),
            min=st["min"], max=st["max"], peak_abs=st["peak_abs"], rms=st["rms"],
            zero_fraction=st["zero_fraction"], rail_fraction=st["rail_fraction"],
            lr_equal_fraction=st["lr_equal_fraction"],
            distinct_values=st["distinct_values"], flags=flags,
            sha256=hashlib.sha256(pcm).hexdigest(),
            source_member=member, source_wav_crc32=r["crc32"],
            drummer=meta["drummer"], session=meta["session"],
            style=meta["style"], bpm=int(meta["bpm"]),
            time_signature=meta["time_signature"], split=meta["split"],
            midi_duration_s=float(meta["duration"]),
        )
        index_rows.append(row)
        total_bytes += len(pcm)
        total_values += st["value_count"]

    idx_path = os.path.join(idx_dir, "samples.jsonl")
    with open(idx_path + ".tmp", "w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(idx_path + ".tmp", idx_path)

    sizes = sorted(r["value_count"] for r in index_rows)
    summary = dict(
        dataset_id=DATASET_ID, series_id=SERIES_ID, sample_count=len(index_rows),
        total_size_bytes=total_bytes, total_values=total_values,
        median_value_count=sizes[len(sizes) // 2], min_value_count=sizes[0],
        max_value_count=sizes[-1],
        global_min=min(r["min"] for r in index_rows),
        global_max=max(r["max"] for r in index_rows),
        max_zero_fraction=max(r["zero_fraction"] for r in index_rows),
        max_rail_fraction=max(r["rail_fraction"] for r in index_rows),
        max_lr_equal_fraction=max(r["lr_equal_fraction"] for r in index_rows),
        min_peak_abs=min(r["peak_abs"] for r in index_rows),
        min_distinct_values=min(r["distinct_values"] for r in index_rows),
        flagged=[dict(member=m, flags=fl) for m, fl in flagged],
        per_drummer={d: sum(1 for r in index_rows if r["drummer"] == d)
                     for d in sorted({r["drummer"] for r in index_rows})},
        max_abs_audio_minus_midi_duration_s=round(max(
            abs(r["duration_s"] - r["midi_duration_s"]) for r in index_rows), 6),
    )
    os.makedirs(os.path.dirname(a.stats_out), exist_ok=True)
    with open(a.stats_out, "w") as f:
        json.dump(summary, f, indent=2, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
