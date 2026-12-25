#!/usr/bin/env python3
"""Independent verifier for aws_airborne_object_tracking_sky_camera_frames_u8.

Does not import scripts/aot.py. Re-reads selection.tsv, re-checks every pinned
source PNG (size, MD5 = S3 ETag), decodes it with a separate PNG reader
(own chunk walker, flat-buffer per-byte unfilter for filters 0-4), byte-compares
the decoded raster with the emitted sample, recomputes every index field and
statistic, applies the same degeneracy policy as build, checks the sample
directory against the index, and checks the manifest counts.

Usage: aot_verify.py <data_root> <recipe_dir>
"""
from __future__ import annotations

import hashlib
import json
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "aws_airborne_object_tracking_sky_camera_frames_u8"
SERIES_ID = "sky_camera_grey_level_u8"
W, H = 2448, 2048
N_FRAMES = 72
# Aggregate SHA-256 over "<sample name>\t<sample sha256>\n" lines in index
# order; pinned after the first verified build (empty = report only).
AGGREGATE_SHA256 = "04b5cd66e871f8ea1fd16d18ba2ec19e2154d8e3c24b50c14bf4815535064213"


def fail(msg):
    raise SystemExit(f"FATAL: {msg}")


def be32(b, o):
    return (b[o] << 24) | (b[o + 1] << 16) | (b[o + 2] << 8) | b[o + 3]


def png_pixels(data: bytes, w: int, h: int) -> bytes:
    if data[:8] != bytes([137, 80, 78, 71, 13, 10, 26, 10]):
        fail("PNG signature")
    o = 8
    chunks = []
    while True:
        if o + 8 > len(data):
            fail("PNG ends before IEND")
        n = be32(data, o)
        t = data[o + 4:o + 8]
        if o + 12 + n > len(data):
            fail("PNG chunk overruns file")
        if zlib.crc32(data[o + 4:o + 8 + n]) & 0xFFFFFFFF != be32(data, o + 8 + n):
            fail(f"PNG chunk CRC {t!r}")
        chunks.append((t, data[o + 8:o + 8 + n]))
        o += 12 + n
        if t == b"IEND":
            break
    if o != len(data):
        fail("bytes after IEND")
    types = [t for t, _ in chunks]
    if types[0] != b"IHDR" or types.count(b"IHDR") != 1:
        fail("IHDR placement")
    ih = chunks[0][1]
    if len(ih) != 13 or be32(ih, 0) != w or be32(ih, 4) != h or tuple(ih[8:13]) != (8, 0, 0, 0, 0):
        fail(f"IHDR {ih.hex()} is not {w}x{h} grey8 non-interlaced")
    idx = [i for i, t in enumerate(types) if t == b"IDAT"]
    if not idx or idx != list(range(idx[0], idx[-1] + 1)):
        fail("IDAT chunks missing or not consecutive")
    for t in types:
        if t in (b"PLTE", b"tRNS") or (not (t[0] & 32) and t not in (b"IHDR", b"IDAT", b"IEND")):
            fail(f"unexpected critical chunk {t!r}")
    z = zlib.decompressobj()
    raw = z.decompress(b"".join(chunks[i][1] for i in idx)) + z.flush()
    if not z.eof or z.unused_data:
        fail("IDAT zlib stream not cleanly terminated")
    if len(raw) != h * (w + 1):
        fail(f"inflated {len(raw)} bytes, want {h * (w + 1)}")
    out = bytearray(w * h)
    for y in range(h):
        f = raw[y * (w + 1)]
        src = y * (w + 1) + 1
        dst = y * w
        up = dst - w
        if f > 4:
            fail(f"filter type {f} row {y}")
        if f == 0:
            out[dst:dst + w] = raw[src:src + w]
            continue
        for x in range(w):
            r = raw[src + x]
            a = out[dst + x - 1] if x else 0
            b = out[up + x] if y else 0
            c = out[up + x - 1] if (x and y) else 0
            if f == 1:
                p = a
            elif f == 2:
                p = b
            elif f == 3:
                p = (a + b) // 2
            else:
                est = a + b - c
                da, db, dc = abs(est - a), abs(est - b), abs(est - c)
                p = a if (da <= db and da <= dc) else (b if db <= dc else c)
            out[dst + x] = (r + p) % 256
    return bytes(out)


def stats(pix: bytes):
    hist = [0] * 256
    for v in range(256):
        hist[v] = pix.count(v.to_bytes(1, "little"))
    n = len(pix)
    if sum(hist) != n:
        fail("histogram mismatch")
    nz = [v for v in range(256) if hist[v]]
    mean = sum(v * c for v, c in enumerate(hist)) / n
    std = (sum(c * (v - mean) ** 2 for v, c in enumerate(hist)) / n) ** 0.5
    mode = max(range(256), key=lambda v: hist[v])
    return {
        "min": nz[0], "max": nz[-1], "mean": round(mean, 4), "std": round(std, 4),
        "distinct_values": len(nz), "modal_value": mode,
        "modal_fraction": round(hist[mode] / n, 6),
        "zero_fraction": round(hist[0] / n, 6),
        "saturated_fraction": round(hist[255] / n, 6),
    }


def main():
    data_root = Path(sys.argv[1])
    recipe = Path(sys.argv[2])
    lines = (recipe / "selection.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    sel = [dict(zip(head, l.split("\t"))) for l in lines[1:] if l.strip()]
    if len(sel) != N_FRAMES:
        fail(f"selection rows {len(sel)}")
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != N_FRAMES:
        fail(f"index rows {len(rows)} != {N_FRAMES}")
    sdir = data_root / "samples" / DATASET_ID / SERIES_ID
    dl = data_root / "downloads" / DATASET_ID / "frames"
    seen_hash = set()
    seen_seq = set()
    agg = hashlib.sha256()
    names = []
    for i, (s, r) in enumerate(zip(sel, rows)):
        key = s["key"]
        if s["sequence_id"] in seen_seq:
            fail(f"duplicate sequence {s['sequence_id']}")
        seen_seq.add(s["sequence_id"])
        if not key.startswith(f"{s['part']}/Images/{s['sequence_id']}/") or not key.endswith(".png"):
            fail(f"key/part/sequence mismatch {key}")
        fname = key.split("/")[-1]
        src = (dl / s["part"] / fname).read_bytes()
        if len(src) != int(s["size_bytes"]):
            fail(f"{key}: size {len(src)}")
        if hashlib.md5(src).hexdigest() != s["etag_md5"]:
            fail(f"{key}: MD5 differs from pinned ETag")
        pix = png_pixels(src, W, H)
        name = f"{i:02d}_{s['part']}_{s['sequence_id']}_{fname[:19]}.u8"
        names.append(name)
        sample = (sdir / name).read_bytes()
        if sample != pix:
            fail(f"{name}: sample bytes differ from independent decode")
        st = stats(pix)
        if st["min"] == st["max"] or st["distinct_values"] < 32 or st["modal_fraction"] > 0.5 \
                or st["zero_fraction"] > 0.5 or st["saturated_fraction"] > 0.5:
            fail(f"{name}: degenerate frame {st}")
        h = hashlib.sha256(pix).hexdigest()
        if h in seen_hash:
            fail(f"{name}: duplicate payload")
        seen_hash.add(h)
        agg.update(f"{name}\t{h}\n".encode())
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": W * H, "value_count": W * H,
            "sample_shape": [H, W], "source_key": key,
            "source_size_bytes": int(s["size_bytes"]), "source_etag_md5": s["etag_md5"],
            "sequence_id": s["sequence_id"], "part": s["part"],
            "frames_in_sequence": int(s["frames_in_sequence"]),
            "middle_index": int(s["middle_index"]), "sha256": h, **st,
        }
        if r != want:
            diff = {k: (r.get(k), want.get(k)) for k in set(r) | set(want) if r.get(k) != want.get(k)}
            fail(f"{name}: index row mismatch {diff}")
        print(f"ok {name} mean={st['mean']} std={st['std']}", flush=True)
    on_disk = sorted(p.name for p in sdir.iterdir())
    if on_disk != sorted(names):
        fail("sample directory does not match index")
    man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series")
    if ser[0]["sample_count"] != N_FRAMES or ser[0]["total_size_bytes"] != N_FRAMES * W * H:
        fail("manifest sample_count/total_size_bytes do not match output")
    digest = agg.hexdigest()
    if AGGREGATE_SHA256 and digest != AGGREGATE_SHA256:
        fail(f"aggregate sha256 {digest} != pinned {AGGREGATE_SHA256}")
    print(f"verified samples={N_FRAMES} bytes={N_FRAMES * W * H} aggregate_sha256={digest}"
          f"{' (pinned)' if AGGREGATE_SHA256 else ' (not pinned yet)'}")


if __name__ == "__main__":
    main()
