#!/usr/bin/env python3
"""Independent verifier for google_audioset_vggish_embeddings_u8.

Re-derives every sample from the local features.tar.gz prefix with a separate
decode path (stdlib tarfile stream reader, its own TFRecord and protobuf
walkers), then checks the emitted files, the index, the manifest totals and
degeneracy rules. It does not import the build module.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tarfile
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "google_audioset_vggish_embeddings_u8"
SERIES_ID = "audioset_vggish_audio_embedding_u8"
KEPT = ["eval", "bal_train"]
STOP = "unbal_train"
DIM = 128


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


# CRC32C (Castagnoli), reflected, built independently of the build module.
_T = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = (_c >> 1) ^ (0x82F63B78 & -(_c & 1))
    _T.append(_c)


def mcrc(data: bytes) -> int:
    c = 0xFFFFFFFF
    t = _T
    for b in data:
        c = t[(c ^ b) & 0xFF] ^ (c >> 8)
    c ^= 0xFFFFFFFF
    return ((c >> 15 | c << 17) + 0xA282EAD8) & 0xFFFFFFFF


def records(blob: bytes, name: str):
    off = 0
    while off < len(blob):
        hdr = blob[off:off + 12]
        if len(hdr) < 12:
            fail(f"{name}: short TFRecord header")
        n, hc = struct.unpack("<QI", hdr)
        if mcrc(hdr[:8]) != hc:
            fail(f"{name}: length CRC")
        body = blob[off + 12:off + 12 + n]
        tail = blob[off + 12 + n:off + 16 + n]
        if len(body) != n or len(tail) != 4 or mcrc(body) != struct.unpack("<I", tail)[0]:
            fail(f"{name}: body CRC or truncation")
        yield body
        off += 16 + n


def varint(b: bytes, i: int):
    v = s = 0
    while True:
        x = b[i]
        i += 1
        v |= (x & 127) << s
        if x < 128:
            return v, i
        s += 7


def fields(b: bytes):
    i = 0
    while i < len(b):
        k, i = varint(b, i)
        w = k & 7
        if w == 2:
            n, i = varint(b, i)
            yield k >> 3, w, b[i:i + n]
            i += n
        elif w == 0:
            v, i = varint(b, i)
            yield k >> 3, w, v
        elif w == 5:
            yield k >> 3, w, b[i:i + 4]
            i += 4
        elif w == 1:
            yield k >> 3, w, b[i:i + 8]
            i += 8
        else:
            raise ValueError(f"wire type {w}")


def embedding_frames(seq_example: bytes) -> list[bytes]:
    """Return the audio_embedding bytes_list values in order (one per Feature)."""
    found = None
    for f, w, v in fields(seq_example):
        if f != 2:
            continue
        for _, _, entry in fields(v):  # FeatureLists.feature_list map entries
            key = val = None
            for ef, _, ev in fields(entry):
                if ef == 1:
                    key = ev
                elif ef == 2:
                    val = ev
            if key != b"audio_embedding":
                fail(f"unexpected feature list {key!r}")
            frames = []
            for ff, _, feat in fields(val or b""):
                if ff != 1:
                    fail("bad FeatureList field")
                kinds = list(fields(feat))
                if len(kinds) != 1 or kinds[0][0] != 1:
                    fail("audio_embedding frame is not a bytes_list")
                vals = [x for (vf, vw, x) in fields(kinds[0][2]) if vf == 1 and vw == 2]
                if len(vals) != 1:
                    fail(f"audio_embedding frame has {len(vals)} values")
                frames.append(bytes(vals[0]))
            found = frames
    if not found:
        fail("missing audio_embedding")
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", type=Path, required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--prefix", required=True)
    a = ap.parse_args()
    root = Path(a.data_dir)
    root = root if root.is_absolute() else a.repo_root / root
    manifest = tomllib.loads(a.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest primary series missing")
    series = series[0]
    if (series["numeric_kind"], series["bit_width"]) != ("uint", 8):
        fail("manifest kind/width")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {}
    for r in rows:
        if r["dataset_id"] != DATASET_ID or r["series_id"] != SERIES_ID:
            fail(f"index row ids {r['dataset_id']}/{r['series_id']}")
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != ("uint", 8, "little", 1):
            fail(f"index row typing {r['sample_path']}")
        if r["sample_size_bytes"] != r["value_count"] or r["value_count"] % DIM or r["value_count"] == 0:
            fail(f"index row size {r['sample_path']}")
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r
    total = sum(r["sample_size_bytes"] for r in rows)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total}")

    series_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {str(p.relative_to(root)) for p in series_dir.rglob("*") if p.is_file()}
    if on_disk != set(by_path):
        fail(f"sample files and index differ: extra={len(on_disk - set(by_path))} missing={len(set(by_path) - on_disk)}")
    stray = {p.name for p in (root / "samples" / DATASET_ID).iterdir()} - {SERIES_ID}
    if stray:
        fail(f"unexpected entries under samples/{DATASET_ID}: {sorted(stray)}")

    prefix = root / a.prefix
    hist = Counter()
    frames_hist = Counter()
    split_order: list[str] = []
    ordinal = 0
    derived = 0
    constant = 0
    low_distinct = 0
    with tarfile.open(prefix, mode="r|gz") as tar:
        for ti in tar:
            parts = ti.name.rstrip("/").split("/")
            split = parts[1] if len(parts) > 1 else ""
            if split == STOP:
                break
            if split and split not in split_order:
                split_order.append(split)
            if ti.isdir():
                continue
            if not ti.isfile() or split not in KEPT or len(parts) != 3 or not parts[2].endswith(".tfrecord"):
                fail(f"unexpected tar member {ti.name}")
            blob = tar.extractfile(ti).read()
            if len(blob) != ti.size:
                fail(f"short read for {ti.name}")
            for k, rec in enumerate(records(blob, ti.name)):
                frames = embedding_frames(rec)
                if any(len(f) != DIM for f in frames):
                    fail(f"{ti.name}#{k}: frame width != {DIM}")
                data = b"".join(frames)
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{split}/{ordinal:05d}_{k:03d}.bin"
                row = by_path.get(rel)
                if row is None:
                    fail(f"re-derived segment {rel} is not indexed")
                stored = (root / rel).read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                if stored != data or row.get("sha256") != digest:
                    fail(f"{rel}: stored bytes differ from re-derived embedding frames")
                if row["value_count"] != len(frames) * DIM or row.get("sample_shape") != [len(frames), DIM]:
                    fail(f"{rel}: shape mismatch")
                counts = Counter(data)
                if len(counts) == 1:
                    constant += 1
                if len(counts) < 16:
                    low_distinct += 1
                hist.update(counts)
                frames_hist[len(frames)] += 1
                derived += 1
            ordinal += 1
        else:
            fail(f"tar stream ended before the {STOP} header")
    if split_order != KEPT:
        fail(f"split order {split_order} != {KEPT}")
    if derived != len(rows):
        fail(f"re-derived {derived} segments, index has {len(rows)}")
    if constant:
        fail(f"{constant} constant samples")
    if low_distinct > len(rows) // 100:
        fail(f"{low_distinct} samples with fewer than 16 distinct values")
    n = sum(hist.values())
    zero, top = hist[0] / n, hist[255] / n
    if len(hist) != 256 or zero > 0.25 or top > 0.25 or max(hist.values()) / n > 0.25:
        fail(f"degenerate value distribution distinct={len(hist)} zero={zero:.4f} max={top:.4f}")
    values = sorted(r["value_count"] for r in rows)
    median = values[len(values) // 2] if len(values) % 2 else (values[len(values) // 2 - 1] + values[len(values) // 2]) / 2
    if median < 1000:
        fail(f"median sample values {median} < 1000")
    print(json.dumps({
        "verify": "ok",
        "samples": len(rows),
        "bytes": total,
        "tar_members": ordinal,
        "frames_histogram": dict(sorted(frames_hist.items())),
        "median_values": median,
        "zero_fraction": round(zero, 6),
        "max_value_fraction": round(top, 6),
        "low_distinct_samples": low_distinct,
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
