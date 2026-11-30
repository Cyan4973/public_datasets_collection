#!/usr/bin/env python3
"""Independent verification of the built samples.

Re-walks every downloaded container with its own minimal chunk walker (not
wavecodec.py), checks the format block, compares the stored sample byte for
byte with the source data chunk, recomputes statistics from the *stored*
float32 values, re-applies the degeneracy policy, and checks index and
manifest totals.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import operator
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "internetarchive_librivox_hires_speech_f32"
SERIES_ID = "edwards_read_speech_pcm_f32_192k_mono"
CHUNK_BYTES = 8 * 1024 * 1024
# Same policy constants as build_samples.py (kept literal on purpose).
MAX_ABS = 16.0
MIN_RMS = 1e-4
MAX_ZERO_FRACTION = 0.5
MIN_DISTINCT_HEAD = 10000
DISTINCT_HEAD_VALUES = 1_000_000

GUID_TAIL = bytes.fromhex("f3acd3118cd100c04f8edb8a")


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def locate(path: Path) -> tuple[bytes, int, int]:
    """Return (fmt payload, data offset, data size) for a W64 or RIFF file."""
    size = path.stat().st_size
    fmt = data = None
    with path.open("rb") as fh:
        head = fh.read(40)
        if head[:4] == b"riff" and head[24:28] == b"wave" and head[28:40] == GUID_TAIL:
            if struct.unpack_from("<Q", head, 16)[0] != size:
                fail(f"{path.name}: w64 size field")
            pos, hdr, aligned = 40, 24, 8
        elif head[:4] == b"RIFF" and head[8:12] == b"WAVE":
            if struct.unpack_from("<I", head, 4)[0] + 8 != size:
                fail(f"{path.name}: RIFF size field")
            pos, hdr, aligned = 12, 8, 2
        else:
            fail(f"{path.name}: unknown container")
        while pos + hdr <= size:
            fh.seek(pos)
            h = fh.read(hdr)
            if hdr == 24:
                name = h[:4] if h[4:16] == GUID_TAIL else None
                length = struct.unpack_from("<Q", h, 16)[0] - 24
            else:
                name = h[:4]
                length = struct.unpack_from("<I", h, 4)[0]
            if length < 0 or pos + hdr + length > size:
                fail(f"{path.name}: chunk overrun at {pos}")
            if name == b"fmt ":
                fmt = fh.read(length)
            elif name == b"data":
                data = (pos + hdr, length)
            step = hdr + length
            pos += step + (-step) % aligned if hdr == 24 else step + (length & 1)
    if fmt is None or data is None:
        fail(f"{path.name}: fmt or data chunk missing")
    return fmt, data[0], data[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pinned", required=True)
    ap.add_argument("--audio-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if sys.byteorder != "little":
        fail("verify assumes a little-endian host")

    data_root = Path(args.data_root)
    with open(args.pinned, newline="", encoding="utf-8") as fh:
        pins = list(csv.DictReader(fh, delimiter="\t"))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [r.get("sample_id") for r in rows] != [p["sample_id"] for p in pins]:
        fail("index rows do not match the pinned sample list and order")
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in series_dir.iterdir())
    expected_files = sorted(f"{p['sample_id']}.bin" for p in pins)
    if on_disk != expected_files:
        fail(f"sample directory content {on_disk} != expected {expected_files}")

    total_bytes = total_values = 0
    for pin, row in zip(pins, rows):
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                          ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                          ("float_format", "ieee754")):
            if row.get(key) != want:
                fail(f"{pin['sample_id']}: index {key}={row.get(key)!r} != {want!r}")
        sample = data_root / row["sample_path"]
        if sample.parent != series_dir:
            fail(f"{pin['sample_id']}: sample path outside the series directory")
        size = sample.stat().st_size
        if size != row["sample_size_bytes"] or size != 4 * row["value_count"] or size != int(pin["data_bytes"]):
            fail(f"{pin['sample_id']}: size {size} disagrees with index/pin")

        src = Path(args.audio_dir) / pin["file_name"]
        fmt, off, length = locate(src)
        tag, ch, rate, byte_rate, align, bits = struct.unpack_from("<HHIIHH", fmt, 0)
        if (tag, ch, rate, byte_rate, align, bits) != (3, 1, 192000, 768000, 4, 32):
            fail(f"{pin['file_name']}: fmt {(tag, ch, rate, byte_rate, align, bits)} is not float32/mono/192 kHz")
        if (off, length) != (int(pin["data_offset"]), size):
            fail(f"{pin['file_name']}: data chunk {off}+{length} != sample")

        sha = hashlib.sha256()
        n = zeros = 0
        total = sumsq = 0.0
        mn, mx = math.inf, -math.inf
        head: set = set()
        with src.open("rb") as fs, sample.open("rb") as fo:
            fs.seek(off)
            while True:
                raw = fo.read(CHUNK_BYTES)
                if not raw:
                    break
                if fs.read(len(raw)) != raw:
                    fail(f"{pin['sample_id']}: stored bytes differ from source data chunk near value {n}")
                sha.update(raw)
                a = array.array("f")
                a.frombytes(raw)
                total += sum(a)
                sumsq += sum(map(operator.mul, a, a))
                mn, mx = min(mn, min(a)), max(mx, max(a))
                zeros += a.count(0.0)
                if n < DISTINCT_HEAD_VALUES:
                    head.update(a[: DISTINCT_HEAD_VALUES - n])
                n += len(a)
        if not (math.isfinite(total) and math.isfinite(sumsq)):
            fail(f"{pin['sample_id']}: NaN/Inf present")
        rms = math.sqrt(sumsq / n)
        if sha.hexdigest() != row["sha256"]:
            fail(f"{pin['sample_id']}: sha256 mismatch")
        if n != row["value_count"] or zeros != row["zero_count"]:
            fail(f"{pin['sample_id']}: value/zero count mismatch")
        if mn != row["min"] or mx != row["max"]:
            fail(f"{pin['sample_id']}: stored-float32 min/max {mn!r}/{mx!r} != index {row['min']!r}/{row['max']!r}")
        if abs(rms - row["rms"]) > 1e-8 * max(1.0, rms) + 1e-9:
            fail(f"{pin['sample_id']}: rms {rms} != index {row['rms']}")
        if zeros == n or mn == mx:
            fail(f"{pin['sample_id']}: all-zero or constant")
        if zeros / n > MAX_ZERO_FRACTION:
            fail(f"{pin['sample_id']}: zero fraction {zeros / n:.3f}")
        if rms < MIN_RMS:
            fail(f"{pin['sample_id']}: rms {rms:.3g} below {MIN_RMS}")
        if max(abs(mn), abs(mx)) > MAX_ABS:
            fail(f"{pin['sample_id']}: peak beyond +-{MAX_ABS}")
        if len(head) < MIN_DISTINCT_HEAD:
            fail(f"{pin['sample_id']}: only {len(head)} distinct values in the head window")
        total_bytes += size
        total_values += n
        print(f"verified {pin['sample_id']} values={n} min={mn:.6g} max={mx:.6g} rms={rms:.6g} zeros={zeros} distinct_1m={len(head)}", flush=True)

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare the series exactly once")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail(f"primary bytes {total_bytes} exceed 1e9")
    print(f"verify_summary samples={len(rows)} values={total_values} bytes={total_bytes} ok")


if __name__ == "__main__":
    main()
