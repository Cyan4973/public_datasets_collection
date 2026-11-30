#!/usr/bin/env python3
"""Build the CMU ARCTIC BDL electroglottograph (EGG) int16 samples.

Local files only. Opens the pinned WAVEGG zip with stdlib zipfile, walks the
RIFF chunks of every orig/arctic_[ab]NNNN.wav member, asserts PCM / 2 channels
/ 32000 Hz / 16 bit, keeps channel index 1 (the laryngograph signal) and writes
it unchanged as little-endian int16, one sample per utterance.

Channel-identity check (per file): roughness(ch) = mean|x[k+1]-x[k]| divided by
mean|x - mean(x)|. The EGG is a smooth quasi-periodic glottal waveform on a
drifting baseline and has roughness ~0.015; the speech microphone channel has
~0.2. A file is kept only when roughness(ch1) * IDENTITY_FACTOR <= roughness(ch0)
(i.e. channel 1 is at least 3x smoother); otherwise it is skipped and logged
as a possible channel swap. More than MAX_SKIPPED skipped files is fatal.

Quality policy: an EGG channel with fewer than MIN_DISTINCT distinct values or
one value above 50% of its frames is dropped and logged (dead channel).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import operator
import re
import struct
import sys
import zipfile
from array import array
from pathlib import Path

DATASET_ID = "cmu_arctic_bdl_egg_laryngograph_i16"
SERIES_ID = "bdl_egg_laryngograph_32khz_i16"
ZIP_NAME = "cmu_us_bdl_arctic-WAVEGG.zip"
ZIP_SIZE = 379_550_478
MEMBER_RE = re.compile(r"cmu_us_bdl_arctic/orig/(arctic_[ab]\d{4})\.wav")
EXPECTED_WAVS = 1131
SAMPLE_RATE = 32000
CHANNELS = 2
BITS = 16
EGG_CHANNEL = 1
IDENTITY_FACTOR = 3.0
MAX_SKIPPED = 11  # 1% of 1131
MIN_DISTINCT = 256
MIN_FRAMES = 1000

assert sys.byteorder == "little", "this builder assumes a little-endian host"


def parse_riff(buf: bytes, name: str) -> tuple[bytes, list[str]]:
    """Return the data-chunk payload after validating the fmt chunk."""
    if len(buf) < 12 or buf[:4] != b"RIFF" or buf[8:12] != b"WAVE":
        raise SystemExit(f"{name}: not a RIFF/WAVE file")
    riff_size = struct.unpack_from("<I", buf, 4)[0]
    if riff_size + 8 != len(buf):
        raise SystemExit(f"{name}: RIFF size {riff_size + 8} != member size {len(buf)}")
    pos = 12
    fmt = None
    data = None
    chunk_ids: list[str] = []
    while pos + 8 <= len(buf):
        cid = buf[pos:pos + 4]
        size = struct.unpack_from("<I", buf, pos + 4)[0]
        body = buf[pos + 8:pos + 8 + size]
        if len(body) != size:
            raise SystemExit(f"{name}: truncated chunk {cid!r}")
        chunk_ids.append(cid.decode("latin-1"))
        if cid == b"fmt ":
            if fmt is not None or size < 16:
                raise SystemExit(f"{name}: bad or duplicate fmt chunk")
            fmt = struct.unpack_from("<HHIIHH", body, 0)
        elif cid == b"data":
            if data is not None:
                raise SystemExit(f"{name}: duplicate data chunk")
            data = body
        pos += 8 + size + (size & 1)
    if pos != len(buf):
        raise SystemExit(f"{name}: trailing bytes after last RIFF chunk")
    if fmt is None or data is None:
        raise SystemExit(f"{name}: missing fmt or data chunk")
    tag, ch, rate, byte_rate, align, bits = fmt
    if (tag, ch, rate, bits) != (1, CHANNELS, SAMPLE_RATE, BITS) or align != 4 or byte_rate != rate * 4:
        raise SystemExit(f"{name}: unexpected format {fmt}")
    if len(data) % 4:
        raise SystemExit(f"{name}: data chunk not a whole number of frames")
    return data, chunk_ids


def roughness(x: array) -> float:
    n = len(x)
    mean = sum(x) / n
    dev = sum(abs(v - mean) for v in x) / n
    if dev == 0:
        return float("inf")
    mad = sum(map(abs, map(operator.sub, x[1:], x[:-1]))) / (n - 1)
    return mad / dev


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()

    data_root = args.data_root.resolve()
    zpath = args.download_dir / ZIP_NAME
    if not zpath.is_file() or zpath.stat().st_size != ZIP_SIZE:
        raise SystemExit(f"missing or wrong-size {zpath}; run download.sh")
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    summary_path = data_root / "filtered" / DATASET_ID / "build_summary.json"
    for p in (samples_dir, index_path.parent, summary_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()

    rows = []
    skipped = []
    other_chunks = {}
    with zipfile.ZipFile(zpath) as zf:
        members = sorted((m for m in zf.infolist() if MEMBER_RE.fullmatch(m.filename)), key=lambda m: m.filename)
        if len(members) != EXPECTED_WAVS:
            raise SystemExit(f"expected {EXPECTED_WAVS} wav members, found {len(members)}")
        for i, info in enumerate(members):
            utt = MEMBER_RE.fullmatch(info.filename).group(1)
            buf = zf.read(info)  # zipfile verifies the member CRC-32
            data, chunk_ids = parse_riff(buf, info.filename)
            if chunk_ids != ["fmt ", "data"]:
                other_chunks[utt] = chunk_ids
            frames = array("h")
            frames.frombytes(data)
            speech = frames[0::2]
            egg = frames[EGG_CHANNEL::2]
            n = len(egg)
            if n < MIN_FRAMES:
                skipped.append({"utterance": utt, "reason": f"only {n} frames"})
                print(f"SKIP {utt}: only {n} frames", flush=True)
                continue
            r_egg = roughness(egg)
            r_speech = roughness(speech)
            if not (r_egg * IDENTITY_FACTOR <= r_speech):
                skipped.append({"utterance": utt, "reason": "channel identity check failed (possible swap)",
                                "roughness_ch1": r_egg, "roughness_ch0": r_speech})
                print(f"SKIP {utt}: channel identity check failed roughness ch1={r_egg:.4f} ch0={r_speech:.4f}", flush=True)
                continue
            hist = collections.Counter(egg)
            distinct = len(hist)
            counts_top = hist.most_common(1)[0][1]
            if distinct < MIN_DISTINCT or counts_top * 2 > n:
                skipped.append({"utterance": utt, "reason": f"degenerate EGG channel ({distinct} distinct)"})
                print(f"SKIP {utt}: degenerate EGG channel distinct={distinct}", flush=True)
                continue
            out_bytes = egg.tobytes()
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{utt}.bin"
            (data_root / rel).write_bytes(out_bytes)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(out_bytes),
                "value_count": n,
                "source_member": info.filename,
                "source_member_crc32": f"{info.CRC:08x}",
                "sample_rate_hz": SAMPLE_RATE,
                "source_channel_index": EGG_CHANNEL,
                "min": min(egg),
                "max": max(egg),
                "distinct_values": distinct,
                "clip_count_neg32768": hist.get(-32768, 0),
                "clip_count_pos32767": hist.get(32767, 0),
                "mode_count": counts_top,
                "roughness_egg_ch1": round(r_egg, 6),
                "roughness_speech_ch0": round(r_speech, 6),
                "sha256": hashlib.sha256(out_bytes).hexdigest(),
            }
            rows.append(row)
            if (i + 1) % 100 == 0:
                print(f"processed {i + 1}/{len(members)}", flush=True)

    if len(skipped) > MAX_SKIPPED:
        raise SystemExit(f"{len(skipped)} files skipped (> {MAX_SKIPPED}); channel layout assumption is unsafe")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "wav_members": EXPECTED_WAVS,
        "samples": len(rows),
        "skipped": skipped,
        "non_standard_chunk_layouts": other_chunks,
        "total_values": sum(sizes),
        "total_bytes": 2 * sum(sizes),
        "min_values": sizes[0],
        "median_values": sizes[len(sizes) // 2],
        "max_values": sizes[-1],
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "clip_count_neg32768_total": sum(r["clip_count_neg32768"] for r in rows),
        "files_with_neg32768_clips": sum(1 for r in rows if r["clip_count_neg32768"]),
        "clip_count_pos32767_total": sum(r["clip_count_pos32767"] for r in rows),
        "files_with_pos32767_clips": sum(1 for r in rows if r["clip_count_pos32767"]),
        "roughness_egg_max": max(r["roughness_egg_ch1"] for r in rows),
        "roughness_speech_min": min(r["roughness_speech_ch0"] for r in rows),
        "roughness_ratio_min": min(r["roughness_speech_ch0"] / r["roughness_egg_ch1"] for r in rows),
    }
    summary_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("skipped",)}, sort_keys=True))
    print(f"skipped={len(skipped)} samples={len(rows)} bytes={summary['total_bytes']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
