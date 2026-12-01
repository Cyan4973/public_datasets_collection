#!/usr/bin/env python3
"""Independent verification of the Groove fill PCM samples.

Re-derives every sample from the downloaded WAV with its own RIFF walker,
checks it byte-for-byte against the emitted file, recomputes the index
statistics from the stored int16 bytes, applies the same degeneracy policy
as build_samples.py and checks manifest totals and acceptance floors.
"""
import argparse
import array
import collections
import csv
import hashlib
import json
import os
import sys
import tomllib
import zlib

DATASET_ID = "magenta_groove_td11_drum_fills_pcm_i16"
SERIES_ID = "groove_td11_fill_pcm_s16_stereo"
MIN_DISTINCT = 1024
MAX_ZERO_FRACTION = 0.9
MAX_LR_EQUAL_FRACTION = 0.95
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
            "endianness", "element_size_bytes", "sample_size_bytes", "value_count")

errors = []


def fail(msg):
    errors.append(msg)
    print("ERROR: " + msg, file=sys.stderr)


def riff_pcm(buf):
    """Return (fmt_tuple, data_bytes) using an independent chunk walk."""
    mv = memoryview(buf)
    if bytes(mv[0:4]) != b"RIFF" or bytes(mv[8:12]) != b"WAVE":
        raise ValueError("not RIFF/WAVE")
    if int.from_bytes(mv[4:8], "little") != len(buf) - 8:
        raise ValueError("RIFF size mismatch")
    chunks = {}
    off = 12
    while off + 8 <= len(buf):
        tag = bytes(mv[off:off + 4]).decode("latin-1")
        n = int.from_bytes(mv[off + 4:off + 8], "little")
        if off + 8 + n > len(buf):
            raise ValueError("chunk %s overruns file" % tag)
        if tag in chunks and tag in ("fmt ", "data"):
            raise ValueError("duplicate %s chunk" % tag)
        chunks[tag] = (off + 8, n)
        off += 8 + n + (n % 2)
    s, n = chunks["fmt "]
    f = mv[s:s + 16]
    fmt = (int.from_bytes(f[0:2], "little"), int.from_bytes(f[2:4], "little"),
           int.from_bytes(f[4:8], "little"), int.from_bytes(f[8:12], "little"),
           int.from_bytes(f[12:14], "little"), int.from_bytes(f[14:16], "little"))
    s, n = chunks["data"]
    return fmt, bytes(mv[s:s + n])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--selection", required=True)
    ap.add_argument("--wav-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()

    manifest = tomllib.load(open(a.manifest, "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one %s series" % SERIES_ID)
        sys.exit(1)
    series = series[0]
    for key, want in (("role", "primary"), ("numeric_kind", "int"),
                      ("bit_width", 16), ("endianness", "little")):
        if series.get(key) != want:
            fail("manifest %s=%r, expected %r" % (key, series.get(key), want))

    with open(a.selection, newline="") as f:
        sel = {r["member"]: r for r in csv.DictReader(f, delimiter="\t")}
    if len(sel) != 646:
        fail("selection has %d members, expected 646" % len(sel))

    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(line) for line in open(idx_path)]
    by_member = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail("index row lacks %s: %s" % (k, r.get("sample_path")))
        if r.get("source_member") in by_member:
            fail("duplicate index row for %s" % r.get("source_member"))
        by_member[r.get("source_member")] = r
    if set(by_member) != set(sel):
        fail("index members differ from pinned selection")

    out_dir = os.path.join(a.data_root, series["output_path"])
    on_disk = sorted(fn for fn in os.listdir(out_dir))
    expected = sorted(os.path.basename(r["sample_path"]) for r in rows)
    if on_disk != expected:
        fail("sample directory content differs from index (%d files vs %d rows)"
             % (len(on_disk), len(expected)))

    total_bytes = total_values = 0
    sizes = []
    for member in sorted(sel):
        r = by_member.get(member)
        if r is None:
            continue
        wav = open(os.path.join(a.wav_dir, member[len("groove/"):]), "rb").read()
        if "%08x" % (zlib.crc32(wav) & 0xFFFFFFFF) != sel[member]["crc32"]:
            fail("%s: WAV CRC-32 differs from central directory pin" % member)
        try:
            fmt, pcm = riff_pcm(wav)
        except (ValueError, KeyError) as exc:
            fail("%s: %s" % (member, exc))
            continue
        if fmt != (1, 2, 44100, 176400, 4, 16):
            fail("%s: fmt %r" % (member, fmt))
        stored = open(os.path.join(a.data_root, r["sample_path"]), "rb").read()
        if stored != pcm:
            fail("%s: sample bytes differ from WAV data chunk" % member)
            continue
        if not r["sample_path"].startswith(series["output_path"]):
            fail("%s: sample_path outside output_path" % member)
        vals = array.array("h", stored)
        if sys.byteorder != "little":
            vals.byteswap()
        hist = collections.Counter(vals)
        n = len(vals)
        lo, hi = min(hist), max(hist)
        frames = n // 2
        lr_eq = sum(1 for i in range(0, n, 2) if vals[i] == vals[i + 1])
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(stored),
            "value_count": n, "frames": frames, "channels": 2,
            "sample_rate_hz": 44100, "min": lo, "max": hi,
            "zero_fraction": round(hist.get(0, 0) / n, 6),
            "rail_fraction": round((hist.get(32767, 0) + hist.get(-32768, 0)) / n, 6),
            "lr_equal_fraction": round(lr_eq / frames, 6),
            "distinct_values": len(hist),
            "sha256": hashlib.sha256(stored).hexdigest(),
            "source_wav_crc32": sel[member]["crc32"],
        }
        exp_flags = []
        if max(abs(lo), abs(hi)) < 1000:
            exp_flags.append("near_silent")
        if checks["rail_fraction"] > 0.001:
            exp_flags.append("clipping")
        if checks["zero_fraction"] > 0.5:
            exp_flags.append("zero_majority")
        checks["flags"] = exp_flags
        for k, v in checks.items():
            if r.get(k) != v:
                fail("%s: index %s=%r, recomputed %r" % (member, k, r.get(k), v))
        if lo == hi:
            fail("%s: constant sample" % member)
        if len(hist) < MIN_DISTINCT:
            fail("%s: %d distinct values < %d" % (member, len(hist), MIN_DISTINCT))
        if hist.get(0, 0) / n > MAX_ZERO_FRACTION:
            fail("%s: zero fraction above %.2f" % (member, MAX_ZERO_FRACTION))
        if lr_eq / frames > MAX_LR_EQUAL_FRACTION:
            fail("%s: dual-mono sample" % member)
        total_bytes += len(stored)
        total_values += n
        sizes.append(n)

    sizes.sort()
    median = sizes[len(sizes) // 2] if sizes else 0
    if series.get("sample_count") != len(rows):
        fail("manifest sample_count %r != realized %d" % (series.get("sample_count"), len(rows)))
    if series.get("total_size_bytes") != total_bytes:
        fail("manifest total_size_bytes %r != realized %d"
             % (series.get("total_size_bytes"), total_bytes))
    if not (total_values >= 10000 or total_bytes >= 100000) or median < 1000:
        fail("acceptance floor not met (values=%d bytes=%d median=%d)"
             % (total_values, total_bytes, median))
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    print("verify samples=%d total_bytes=%d total_values=%d median_values=%d errors=%d"
          % (len(rows), total_bytes, total_values, median, len(errors)))
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
